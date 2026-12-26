"""Explicit study phases, with resumable artifacts and an immutable final protocol."""

import argparse
import json
import os

from filelock import FileLock
from mingjian.common import atomic_json, now
from mingjian.db import init_db
from mingjian.experiments import run_suite
from mingjian.study import freeze_study, load_frozen_study, read_config, study_folder


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("phase", choices=["develop", "freeze", "final", "aggregate", "status"])
    parser.add_argument("--config", default="configs/confirmatory-study.yaml")
    parser.add_argument("--datasets", default="")
    parser.add_argument("--seeds", default="")
    args = parser.parse_args()
    init_db()
    config = read_config(args.config)
    threads = config.get("execution", {}).get("analysis_threads", 4)
    for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[key] = str(threads)
    import torch
    from threadpoolctl import threadpool_limits

    torch.set_num_threads(threads)
    _thread_limits = threadpool_limits(limits=threads)
    folder = study_folder(config["study_id"])

    def progress(a, b, stage=""):
        print(f"{stage} {a}/{b} {now()}", flush=True)

    if args.phase == "develop":
        from mingjian.development import develop_study

        with FileLock(folder / ".development.lock", timeout=0):
            develop_study(args.config, args.datasets.split(",") if args.datasets else None, progress)
    elif args.phase == "freeze":
        frozen = freeze_study(args.config)
        print("Frozen", frozen["study_id"], frozen["source_hash"], flush=True)
    elif args.phase == "status":
        for name in (
            "training-state.json",
            "development-state.json",
            "frozen-protocol.json",
            "final-state.json",
        ):
            path = folder / name
            if path.exists():
                payload = json.loads(path.read_text(encoding="utf-8"))
                print(
                    name,
                    {
                        k: len(v) if isinstance(v, dict) else v
                        for k, v in payload.items()
                        if k in {"models", "policies", "pilots", "runs", "updated_at", "source_hash"}
                    },
                )
            else:
                print(name, "pending")
    elif args.phase == "aggregate":
        from mingjian.aggregate import aggregate_study

        aggregate_study(config["study_id"])
        print("Aggregated verified formal results and claim registry", flush=True)
    else:
        frozen = load_frozen_study(config["study_id"])
        config = frozen["config"]
        state_path = folder / "final-state.json"
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {"runs": {}}
        tasks = args.datasets.split(",") if args.datasets else config["datasets"]
        seeds = [int(s) for s in args.seeds.split(",")] if args.seeds else config["seeds"]
        work = []
        for task in tasks:
            for seed in seeds:
                for family in config["families"]:
                    key = f"{task}/{family}/{seed}"
                    work.append((key, "final_evaluation", "equal_calls"))
                main_key = f"{task}/{frozen['selected_families'][task]}/{seed}"
                work.extend(
                    (main_key, suite, regime)
                    for suite, regime in [
                        ("review", "equal_calls"),
                        ("explanation", "equal_calls"),
                        ("counterfactual", "equal_calls"),
                        ("counterfactual", "equal_time"),
                    ]
                )
                work.append((f"{task}/tabnet/{seed}", "attention", "equal_calls"))
        for key, suite, regime in work:
            run_key = key + "/" + suite + "/" + regime
            if run_key in state["runs"]:
                print("Retain completed", run_key, flush=True)
                continue
            output = run_suite(
                frozen["models"][key]["id"],
                suite=suite,
                profile="research",
                seed=int(key.rsplit("/", 1)[1]),
                confirm_protocol=True,
                study_id=frozen["study_id"],
                budget_regime=regime,
                progress=progress,
            )
            with FileLock(folder / ".final-state.lock", timeout=30):
                state = (
                    json.loads(state_path.read_text(encoding="utf-8"))
                    if state_path.exists()
                    else {"runs": {}}
                )
                state["runs"][run_key] = {"experiment_id": output["experiment_id"], "path": output["path"]}
                state["updated_at"] = now()
                atomic_json(state_path, state)
            print("Completed", run_key, flush=True)


if __name__ == "__main__":
    main()
