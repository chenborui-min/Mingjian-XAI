"""Rerun all secondary attention diagnostics under one recorded CPU math profile.

The frozen backend, protocol, models, policies, primary results and budgets remain
unchanged. Original attention attempts are archived, never mixed into the rerun.
"""

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import psutil
from filelock import FileLock

ROOT = Path(__file__).resolve().parents[1]
STUDY = ROOT / "artifacts/studies/mingjian-2026-v1"
STATE = ROOT / ".runtime/attention-numeric-recovery.json"
ARCHIVE = STUDY / "recovery-attention-runtime"
FROZEN_SOURCE = "96ee81337fa86ef8bb48b9465824be0b640e18598b0a3c7e047b7970e83ae601"


def now():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def read(path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def checksum(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def original_supervisor_alive():
    original = read(ROOT / ".runtime/engineering-continuation.json", {})
    try:
        owner = psutil.Process(original["pid"])
        return owner.is_running() and abs(owner.create_time() - original["created"]) < 0.05
    except (KeyError, psutil.NoSuchProcess):
        return False


def archive_attention(state):
    from mingjian.db import Experiment, transaction
    from mingjian.experiments import source_fingerprint
    from mingjian.study import load_frozen_study

    frozen = load_frozen_study("mingjian-2026-v1")
    assert frozen["source_hash"] == source_fingerprint() == FROZEN_SOURCE
    config = frozen["config"]
    attention = {}
    for task in config["datasets"]:
        for seed in config["seeds"]:
            model_id = frozen["models"][f"{task}/tabnet/{seed}"]["id"]
            identity = str(
                uuid5(NAMESPACE_URL, f"mingjian/{frozen['study_id']}/{model_id}/attention/{seed}/equal_calls")
            )
            attention[f"{task}/tabnet/{seed}/attention/equal_calls"] = identity
    final_path = STUDY / "final-state.json"
    with FileLock(STUDY / ".final-state.lock", timeout=30):
        final = read(final_path)
        primary = {k: v for k, v in final["runs"].items() if k not in attention}
        expected = set()
        for task in config["datasets"]:
            for seed in config["seeds"]:
                expected.update(
                    f"{task}/{family}/{seed}/final_evaluation/equal_calls" for family in config["families"]
                )
                key = f"{task}/{frozen['selected_families'][task]}/{seed}"
                expected.update(
                    f"{key}/{suite}/{regime}"
                    for suite, regime in (
                        ("review", "equal_calls"),
                        ("explanation", "equal_calls"),
                        ("counterfactual", "equal_calls"),
                        ("counterfactual", "equal_time"),
                    )
                )
        if set(primary) != expected or len(primary) != 100:
            raise RuntimeError("All 100 original non-attention runs must complete before this recovery")
        locations = {}
        for identity in attention.values():
            source = (ROOT / "artifacts/experiments" / identity).resolve()
            destination = (ARCHIVE / "experiments" / identity).resolve()
            if not source.is_relative_to(ROOT / "artifacts/experiments") or not destination.is_relative_to(
                ARCHIVE
            ):
                raise RuntimeError("Attention archive path escapes its verified project directory")
            if source.exists() and destination.exists():
                raise RuntimeError("Both old and new attention directories exist; inspect before recovery")
            original = source if source.exists() else destination
            if original.exists():
                protocol = read(original / "protocol.json")
                if protocol["suite"] != "attention" or protocol["source_hash"] != FROZEN_SOURCE:
                    raise RuntimeError("Refusing to archive a different experiment")
            locations[identity] = (source, destination)
        ARCHIVE.mkdir(parents=True, exist_ok=True)
        for name, value in (
            ("original-final-state.json", final),
            ("original-final-execution.json", read(STUDY / "final-execution.json")),
        ):
            if not (ARCHIVE / name).exists():
                write(ARCHIVE / name, value)
        records = []
        with transaction() as session:
            for key, identity in attention.items():
                record = session.get(Experiment, identity)
                if record:
                    records.append(
                        {"run_key": key, "id": record.id, "status": record.status, "summary": record.summary}
                    )
            if not (ARCHIVE / "original-experiment-records.json").exists():
                write(ARCHIVE / "original-experiment-records.json", records)
            for key, identity in attention.items():
                source, destination = locations[identity]
                if source.exists():
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    source.rename(destination)
                record = session.get(Experiment, identity)
                if record:
                    record.status = "failed"
                    record.summary = {"recovery": "original attention archived before uniform CPU-math rerun"}
                final["runs"].pop(key, None)
            final["updated_at"] = now()
            write(final_path, final)
        state["attention_runs"] = attention
        state["retained_non_attention_runs"] = 100
        state["archive_files"] = {
            p.relative_to(ROOT).as_posix(): checksum(p) for p in sorted(ARCHIVE.rglob("*")) if p.is_file()
        }
        state["archived"] = True
        write(STATE, state)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--watch", action="store_true")
    args = parser.parse_args()
    if "GenuineIntel" not in platform.processor():
        raise RuntimeError("This recorded AVX2 strict math profile requires the verified Intel host")
    with FileLock(ROOT / ".runtime/attention-numeric-recovery.lock", timeout=0):
        state = read(STATE, {})
        if state.get("status") == "awaiting_visual_review_and_release_freeze":
            raise RuntimeError("Recovery has already completed; continue visual review instead")
        state.update(
            pid=os.getpid(),
            created=psutil.Process().create_time(),
            source_hash=FROZEN_SOURCE,
            mkl_cbwr="AVX2,STRICT",
            threads_per_process=4,
            workers=4,
            runner_sha256=checksum(Path(__file__).resolve()),
            scope="all ten secondary attention diagnostics only; original non-attention results retained",
            engineering_delivery_complete=False,
        )
        state.setdefault("started_at", now())
        state.setdefault("steps", [])
        try:
            while not state.get("archived"):
                execution = read(STUDY / "final-execution.json", {})
                if execution.get("finished_at") and not original_supervisor_alive():
                    break
                state.update(status="waiting_for_original_executor", updated_at=now())
                write(STATE, state)
                if not args.watch:
                    raise RuntimeError(
                        "Original execution is still active; --watch waits without interrupting it"
                    )
                time.sleep(30)
            if not state.get("archived"):
                if checksum(Path(__file__).resolve()) != state["runner_sha256"]:
                    raise RuntimeError(
                        "Recovery script changed while waiting; inspect and restart it before archiving"
                    )
                state.update(status="archiving_original_attention", updated_at=now())
                write(STATE, state)
                archive_attention(state)
            environment = {
                **os.environ,
                "MKL_CBWR": "AVX2,STRICT",
                "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8",
                **{key: "4" for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS")},
            }
            for name, command in (
                ("uniform_attention_rerun", ["scripts/parallel_study.py", "--workers", "4"]),
                ("postprocessing", ["scripts/finish_study.py", "--watch"]),
            ):
                if any(step["name"] == name and step.get("exit_code") == 0 for step in state["steps"]):
                    continue
                state.update(status=name, updated_at=now())
                write(STATE, state)
                log = ROOT / ".runtime/logs" / ("attention-recovery-" + name + ".log")
                with log.open("a", encoding="utf-8") as output:
                    result = subprocess.run(
                        [sys.executable, "-u", *command],
                        cwd=ROOT,
                        env=environment,
                        stdin=subprocess.DEVNULL,
                        stdout=output,
                        stderr=subprocess.STDOUT,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                        timeout=172800,
                    )
                state["steps"].append({"name": name, "exit_code": result.returncode, "at": now()})
                write(STATE, state)
                if result.returncode:
                    raise RuntimeError(
                        f"{name} failed with exit {result.returncode}; original evidence retained"
                    )
            state.update(status="awaiting_visual_review_and_release_freeze", finished_at=now())
            write(STATE, state)
            write(STUDY / "attention-runtime-recovery.json", state)
        except BaseException as error:
            state.update(status="failed", failure=str(error), updated_at=now())
            write(STATE, state)
            raise


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log = ROOT / ".runtime/logs/attention-recovery-supervisor.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as output:
            output.write(now() + "\n" + traceback.format_exc() + "\n")
        raise
