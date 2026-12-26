import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

import typer
from sqlalchemy import select

from mingjian.auth import bootstrap_users
from mingjian.config import settings
from mingjian.db import Dataset, Experiment, Model, init_db, transaction

app = typer.Typer(no_args_is_help=True, help="明鉴 XAI · 项目本地运行与可复现实验")


def configure_logging(name="application"):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    handler = RotatingFileHandler(
        settings().root / f".runtime/logs/{name}.log", maxBytes=5_000_000, backupCount=3, encoding="utf-8"
    )
    logging.basicConfig(
        level=logging.INFO,
        handlers=[handler, logging.StreamHandler()],
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )


@app.command()
def init():
    """Initialize project-local state and randomly generated bootstrap accounts."""
    from alembic import command
    from alembic.config import Config

    project = Path(__file__).resolve().parents[3]
    migration_config = Config(str(project / "alembic.ini"))
    migration_config.set_main_option("script_location", str(project / "backend/migrations"))
    command.upgrade(migration_config, "head")
    init_db()
    bootstrap_users()
    typer.echo("Initialized. Credentials: .runtime/credentials.json (not committed)")


@app.command()
def bootstrap(
    datasets: str = "credit,bank",
    families: str = "logistic,tree,xgboost,ebm,tabnet,ft_transformer",
    profile: str = "development",
    seeds: str = "17",
    skip_existing: bool = True,
):
    """Download official datasets, train real model packages and publish an initial model.

    Development runs do not open the sealed final test partition. Research
    evaluations are separate, explicitly recorded commands.
    """
    configure_logging("bootstrap")
    init_db()
    bootstrap_users()
    from mingjian.data import download_dataset
    from mingjian.models import publish_model, train_family

    for task in datasets.split(","):
        dataset = download_dataset(task.strip())
        typer.echo(f"Dataset {task}: {dataset.profile['rows']} rows, version {dataset.key}")
        created = []
        for family in families.split(","):
            for seed in [int(v) for v in seeds.split(",")]:
                with transaction() as session:
                    existing = session.scalars(
                        select(Model).where(Model.dataset_id == dataset.id, Model.family == family)
                    ).all()
                same = [
                    m for m in existing if m.manifest["seed"] == seed and m.manifest["profile"] == profile
                ]
                if skip_existing and same:
                    created.append(same[-1])
                    typer.echo(f"Retained immutable model {family} / {seed}: {same[-1].id}")
                    continue

                def progress(current, total, stage="training", task=task, family=family, seed=seed):
                    typer.echo(f"[{task}/{family}/{seed}] {stage} {current}/{total}")

                model = train_family(dataset.id, family.strip(), seed, profile, progress)
                created.append(model)
                typer.echo(
                    f"Saved {family}: AP={model.manifest['metrics']['average_precision']:.4f} (D_gate, development)"
                )
        if created:
            # This initial default is a transparent convenience; it is not chosen
            # from final test outcomes. Subsequent publication is an explicit action.
            candidates = [m for m in created if m.family == "xgboost"] or created
            release = publish_model(candidates[0].id, None)
            typer.echo(f"Published initial model release: {release.id}")
    typer.echo("Bootstrap completed. Final test partitions remain sealed.")


@app.command()
def serve(host: str | None = None, port: int | None = None):
    configure_logging("api")
    import uvicorn

    uvicorn.run(
        "mingjian.api:app",
        host=host or settings().host,
        port=port or settings().port,
        log_level="info",
        access_log=False,
    )


@app.command()
def worker(once: bool = False):
    configure_logging("worker")
    init_db()
    from mingjian.jobs import worker_loop

    worker_loop(once)


@app.command("run-job", hidden=True)
def run_job_command(job_id: str, attempt_id: str | None = None):
    configure_logging("job")
    from mingjian.jobs import run_job

    run_job(job_id, attempt_id=attempt_id)


@app.command()
def dispatcher():
    configure_logging("dispatcher")
    from mingjian.jobs import dispatch_outbox, recover_stale

    while True:
        try:
            recover_stale()
            dispatch_outbox()
        except Exception:
            logging.exception("Outbox dispatch failed; pending intent is preserved")
        time.sleep(2)


@app.command()
def experiment(
    model_id: str,
    suite: str = "explanation",
    profile: str = "development",
    limit: int = 12,
    seed: int = 17,
    confirm_protocol: bool = False,
    study_id: str | None = None,
    budget_regime: str = "equal_calls",
):
    configure_logging("experiments")
    from mingjian.experiments import run_suite

    result = run_suite(
        model_id=model_id,
        suite=suite,
        profile=profile,
        limit=limit,
        seed=seed,
        confirm_protocol=confirm_protocol,
        study_id=study_id,
        budget_regime=budget_regime,
        progress=lambda a, b, stage="": typer.echo(f"{stage} {a}/{b}"),
    )
    from mingjian.common import canonical

    typer.echo(canonical(result))


@app.command()
def status():
    init_db()
    with transaction() as session:
        typer.echo(f"Root: {settings().root}")
        typer.echo(
            f"Database: {'PostgreSQL' if settings().database_url.startswith('postgres') else 'SQLite local mode'}"
        )
        for d in session.scalars(select(Dataset)):
            typer.echo(
                f"{d.task}: {d.profile['rows']} rows / {d.id} / test_unsealed={d.profile.get('test_unsealed')}"
            )
        for m in session.scalars(select(Model)):
            typer.echo(f"{m.family}: {m.id} / {m.state} / seed={m.manifest['seed']}")


@app.command("repair-tracking")
def repair_tracking():
    """Recover failed local tracking from checksum-verified model artifacts."""
    from mingjian.common import atomic_json, now
    from mingjian.models import load_bundle
    from mingjian.tracking import record_training_run

    with transaction() as session:
        models = session.scalars(select(Model)).all()
        tasks = {d.id: d.task for d in session.scalars(select(Dataset))}
    for model in models:
        if model.manifest.get("mlflow_run_id"):
            continue
        load_bundle(model)
        manifest = dict(model.manifest)
        path = settings().root / model.path
        run_id = record_training_run(tasks[model.dataset_id], manifest, path, backfill=True)
        original_error = manifest.pop("tracking_error", None)
        manifest.update(
            mlflow_run_id=run_id, tracking_recovered_at=now(), tracking_original_error=original_error
        )
        atomic_json(path.with_name("manifest.json"), manifest)
        with transaction() as session:
            session.get(Model, model.id).manifest = manifest
            for experiment in session.scalars(
                select(Experiment).where(
                    Experiment.path == path.parent.relative_to(settings().root).as_posix()
                )
            ):
                experiment.summary = manifest
        typer.echo(f"Recovered tracking {model.family}: {run_id}")


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUTF8", "1")
    app()
