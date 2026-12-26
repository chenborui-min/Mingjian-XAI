"""One isolated development unit; every process has independent random state."""

import argparse
import os


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=["review", "budgets"])
    parser.add_argument("task")
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[key] = "4"
    import json
    from pathlib import Path

    import torch
    from mingjian.common import atomic_json, digest
    from mingjian.db import Policy, init_db, transaction
    from mingjian.development import run_budget_pilot
    from mingjian.experiments import run_suite, source_fingerprint
    from mingjian.models import get_model
    from mingjian.study import read_config, select_families, study_folder
    from sqlalchemy import select
    from threadpoolctl import threadpool_limits

    torch.set_num_threads(4)
    _limits = threadpool_limits(limits=4)
    init_db()
    config = read_config()
    folder = study_folder(config["study_id"])
    training = json.loads((folder / "training-state.json").read_text(encoding="utf-8"))
    selected, _ = select_families(config, training["models"])
    key = f"{args.task}/{selected[args.task]}/{args.seed}"
    model = get_model(training["models"][key]["id"])

    def progress(a, b, stage=""):
        print(f"{stage} {a}/{b}", flush=True)

    response = {
        "kind": args.kind,
        "key": key,
        "source_hash": source_fingerprint(),
        "config_digest": digest(config),
        "model_id": model.id,
        "model_sha256": model.checksum,
    }
    if args.kind == "review":
        output = run_suite(model.id, suite="review", limit=10000, seed=args.seed, progress=progress)
        with transaction() as session:
            policy = session.scalar(select(Policy).where(Policy.experiment_id == output["experiment_id"]))
        assert policy.manifest["full_development_validation"]
        response.update(
            policy_id=policy.id, policy_sha256=policy.checksum, experiment_id=output["experiment_id"]
        )
    else:
        response["pilot"] = run_budget_pilot(model, config, folder, progress)
    atomic_json(Path(args.output), response)


if __name__ == "__main__":
    main()
