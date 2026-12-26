import os
from pathlib import Path

from mingjian.common import file_hash
from mingjian.config import settings


def record_training_run(task: str, manifest: dict, model_path: Path, backfill: bool = False) -> str:
    """Log a real model run locally; backfills retain their explicit provenance."""
    import mlflow

    os.environ.setdefault("MLFLOW_ENABLE_SYSTEM_METRICS_LOGGING", "false")
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    mlflow.set_tracking_uri("sqlite:///" + (settings().root / ".runtime/mlflow.db").as_posix())
    name = f"mingjian-{task}"
    experiment = mlflow.get_experiment_by_name(name)
    experiment_id = (
        experiment.experiment_id
        if experiment
        else mlflow.create_experiment(
            name, artifact_location=(settings().root / f"artifacts/tracking/{task}").as_uri()
        )
    )
    with mlflow.start_run(
        experiment_id=experiment_id, run_name=f"{manifest['family']}-{manifest['seed']}"
    ) as run:
        mlflow.log_params(
            {
                "family": manifest["family"],
                "seed": manifest["seed"],
                "profile": manifest["profile"],
                "dataset_checksum": manifest["dataset_checksum"],
                **manifest["config"],
            }
        )
        mlflow.set_tags(
            {
                "model_id": manifest["model_id"],
                "verified_model_sha256": file_hash(model_path),
                "backfilled_from_verified_artifact": str(backfill).lower(),
                "original_training_created_at": manifest["created_at"],
                "evaluation_split": manifest["evaluation_split"],
            }
        )
        mlflow.log_metrics(
            {k: float(v) for k, v in manifest["metrics"].items() if isinstance(v, (int, float))}
        )
        mlflow.log_artifact(str(model_path.with_name("manifest.json")))
        return run.info.run_id
