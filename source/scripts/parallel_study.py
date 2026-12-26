"""Run frozen confirmatory units in isolated, resumable CPU processes."""

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from filelock import FileLock
from mingjian.common import atomic_json, now
from mingjian.config import settings
from mingjian.data import get_dataset
from mingjian.experiments import source_fingerprint, unseal_protocol
from mingjian.models import get_model
from mingjian.study import load_frozen_study, read_config, study_folder


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="configs/confirmatory-study.yaml")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--datasets", default="")
    parser.add_argument("--seeds", default="")
    args = parser.parse_args()
    if not 1 <= args.workers <= 10:
        parser.error("Use 1 to 10 isolated processes")
    study_id = read_config(args.config)["study_id"]
    frozen = load_frozen_study(study_id)
    config = frozen["config"]
    root, folder = settings().root, study_folder(study_id)
    tasks = args.datasets.split(",") if args.datasets else config["datasets"]
    seeds = [int(s) for s in args.seeds.split(",")] if args.seeds else config["seeds"]
    if not set(tasks) <= set(config["datasets"]) or not set(seeds) <= set(config["seeds"]):
        parser.error("Only registered datasets and seeds may be executed")
    threads = int(config["execution"]["analysis_threads"])
    execution = {
        "study_id": study_id,
        "source_hash": frozen["source_hash"],
        "started_at": now(),
        "workers": args.workers,
        "threads_per_process": threads,
        "inference_device": "cpu",
        "units": {},
    }
    record = folder / "final-execution.json"
    with FileLock(folder / ".final-execution.lock", timeout=0):
        # The first dataset transition is serialized before any child can read
        # final labels. Subsequent children only verify the existing protocol.
        for task in tasks:
            key = f"{task}/{frozen['selected_families'][task]}/{seeds[0]}"
            model = get_model(frozen["models"][key]["id"])
            unseal_protocol(model, get_dataset(model.dataset_id), study_id)
        atomic_json(record, execution)
        ordered = sorted(
            tasks, key=lambda t: frozen["selected_families"][t] not in {"tabnet", "ft_transformer"}
        )

        def run(task, seed):
            log = root / ".runtime/logs" / f"final-{study_id}-{task}-{seed}.log"
            started = time.monotonic()
            print("START", task, seed, now(), flush=True)
            with log.open("a", encoding="utf-8") as stream:
                result = subprocess.run(
                    [
                        sys.executable,
                        "-u",
                        "scripts/run_study.py",
                        "final",
                        "--config",
                        args.config,
                        "--datasets",
                        task,
                        "--seeds",
                        str(seed),
                    ],
                    cwd=root,
                    env={
                        **os.environ,
                        **{
                            k: str(threads)
                            for k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS")
                        },
                        "PYTHONUTF8": "1",
                        "PYTHONIOENCODING": "utf-8",
                        "MINGJIAN_TRAINING_DEVICE": "cpu",
                    },
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                    timeout=172800,
                )
            print("DONE" if result.returncode == 0 else "FAILED", task, seed, flush=True)
            return f"{task}/{seed}", {
                "exit_code": result.returncode,
                "seconds": time.monotonic() - started,
                "log": log.relative_to(root).as_posix(),
                "at": now(),
            }

        failures = []
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(run, task, seed): (task, seed) for task in ordered for seed in seeds}
            for future in as_completed(futures):
                try:
                    key, result = future.result()
                    execution["units"][key] = result
                    if result["exit_code"]:
                        failures.append(key)
                except Exception as error:
                    key = "/".join(map(str, futures[future]))
                    execution["units"][key] = {
                        "error": type(error).__name__,
                        "message": str(error),
                        "at": now(),
                    }
                    failures.append(key)
                atomic_json(record, execution)
        execution.update(finished_at=now(), failures=failures)
        atomic_json(record, execution)
        if source_fingerprint() != frozen["source_hash"]:
            raise RuntimeError("Frozen backend source changed during confirmatory execution")
        if failures:
            raise RuntimeError(
                "Some units failed; rerun to resume verified checkpoints: " + ", ".join(failures)
            )
        state = json.loads((folder / "final-state.json").read_text(encoding="utf-8"))
        print("Frozen formal runs recorded:", len(state["runs"]), flush=True)


if __name__ == "__main__":
    main()
