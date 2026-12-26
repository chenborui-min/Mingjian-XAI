"""Coordinate process-isolated development units with one durable state writer."""

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from filelock import FileLock
from mingjian.common import atomic_json, digest, now
from mingjian.config import settings
from mingjian.experiments import source_fingerprint
from mingjian.study import read_config, select_families, study_folder


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    if not 1 <= args.workers <= 10:
        parser.error("Use 1 to 10 isolated workers")
    root = settings().root
    config = read_config()
    folder = study_folder(config["study_id"])
    source, configuration = source_fingerprint(), digest(config)
    training = json.loads((folder / "training-state.json").read_text(encoding="utf-8"))
    selected, selection = select_families(config, training["models"])
    state_path = folder / "development-state.json"
    tasks_dir = folder / "development-tasks" / (source[:16] + "-" + configuration[:16])
    tasks_dir.mkdir(parents=True, exist_ok=True)
    with FileLock(folder / ".development.lock", timeout=1):
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
        if state.get("source_hash") != source or state.get("config_digest") != configuration:
            state = {"policies": {}, "pilots": {}}
        state.update(source_hash=source, config_digest=configuration, selection=selection)
        atomic_json(state_path, state)
        units = []
        # Long neural-model tasks first, so the CPU cores stay occupied.
        ordered = sorted(config["datasets"], key=lambda t: selected[t] not in {"tabnet", "ft_transformer"})
        for task in ordered:
            for seed in config["seeds"]:
                key = f"{task}/{selected[task]}/{seed}"
                if key not in state["policies"]:
                    units.append(("review", task, seed))
        for task in config["datasets"]:
            if task + "/budgets" not in state["pilots"]:
                units.append(("budgets", task, config["seeds"][0]))

        def compute(unit):
            kind, task, seed = unit
            name = f"{task}-{kind}-{seed}"
            output = tasks_dir / (name + ".json")
            log = root / ".runtime/logs" / ("development-" + name + ".log")
            if not output.exists():
                started = time.monotonic()
                print("START", name, now(), flush=True)
                with log.open("w", encoding="utf-8") as stream:
                    result = subprocess.run(
                        [
                            sys.executable,
                            "-u",
                            "scripts/development_task.py",
                            kind,
                            task,
                            "--seed",
                            str(seed),
                            "--output",
                            str(output),
                        ],
                        cwd=root,
                        env={
                            **os.environ,
                            "OMP_NUM_THREADS": "4",
                            "MKL_NUM_THREADS": "4",
                            "OPENBLAS_NUM_THREADS": "4",
                            "PYTHONUTF8": "1",
                            "PYTHONIOENCODING": "utf-8",
                        },
                        stdout=stream,
                        stderr=subprocess.STDOUT,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                        timeout=14400,
                    )
                if result.returncode:
                    raise RuntimeError(f"Development unit failed: {name}; inspect {log}")
                print("DONE", name, f"{time.monotonic() - started:.1f}s", flush=True)
            payload = json.loads(output.read_text(encoding="utf-8"))
            if payload["source_hash"] != source or payload["config_digest"] != configuration:
                raise RuntimeError("Development task identity mismatch")
            return unit, payload

        failures = []
        with ThreadPoolExecutor(max_workers=args.workers) as executor:
            futures = {executor.submit(compute, unit): unit for unit in units}
            for future in as_completed(futures):
                try:
                    (kind, task, _), result = future.result()
                    if source_fingerprint() != source:
                        raise RuntimeError("Source changed during development")
                    if kind == "review":
                        state["policies"][result["key"]] = result["policy_id"]
                    else:
                        state["pilots"][task + "/budgets"] = result["pilot"]
                    state["updated_at"] = now()
                    atomic_json(state_path, state)
                except Exception as error:
                    failures.append({"unit": futures[future], "error": str(error)})
        atomic_json(
            folder / "development-execution.json",
            {
                "source_hash": source,
                "config_digest": configuration,
                "workers": args.workers,
                "threads_per_process": 4,
                "policies": len(state["policies"]),
                "pilots": len(state["pilots"]),
                "failures": failures,
                "at": now(),
            },
        )
        if failures:
            raise RuntimeError("Some development units failed; completed units are retained")
        print(
            "Complete development evidence:",
            len(state["policies"]),
            "policies,",
            len(state["pilots"]),
            "budget pilots",
            flush=True,
        )


if __name__ == "__main__":
    main()
