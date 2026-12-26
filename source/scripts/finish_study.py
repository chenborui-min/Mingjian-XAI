"""After full execution, aggregate verified results and render evidence figures."""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

from filelock import FileLock
from mingjian.common import atomic_json, now
from mingjian.experiments import source_fingerprint
from mingjian.study import load_frozen_study


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--timeout-hours", type=int, default=96)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    folder = root / "artifacts/studies/mingjian-2026-v1"
    frozen = load_frozen_study("mingjian-2026-v1")
    status_path = folder / "postprocess-state.json"
    status = {"started_at": now(), "source_hash": frozen["source_hash"], "steps": [], "passed": False}
    deadline = time.monotonic() + args.timeout_hours * 3600
    with FileLock(folder / ".postprocess.lock", timeout=0):
        try:
            while True:
                if source_fingerprint() != frozen["source_hash"]:
                    raise RuntimeError("Frozen backend changed; refusing postprocessing")
                execution_path, state_path = folder / "final-execution.json", folder / "final-state.json"
                execution = (
                    json.loads(execution_path.read_text(encoding="utf-8")) if execution_path.exists() else {}
                )
                state = (
                    json.loads(state_path.read_text(encoding="utf-8"))
                    if state_path.exists()
                    else {"runs": {}}
                )
                completed = len(state["runs"])
                if execution.get("finished_at") and execution.get("failures"):
                    raise RuntimeError(
                        "Formal executor failed; resume validated checkpoints before postprocessing"
                    )
                if completed == 110 and execution.get("finished_at") and not execution.get("failures"):
                    break
                status.update(status="waiting_for_all_110_runs", completed_runs=completed, updated_at=now())
                atomic_json(status_path, status)
                if not args.watch:
                    raise RuntimeError(
                        "Formal runs incomplete; --watch waits for actual successful completion"
                    )
                if time.monotonic() >= deadline:
                    raise TimeoutError("Postprocess monitor deadline reached; completed evidence is retained")
                time.sleep(30)
            for name, command, timeout in (
                ("formal-aggregation", [sys.executable, "scripts/run_study.py", "aggregate"], 7200),
                (
                    "complete-evidence-figures",
                    [sys.executable, "scripts/export_evidence_figures.py", "--require-complete"],
                    3600,
                ),
                (
                    "engineering-snapshot",
                    [sys.executable, "scripts/collect_verification.py", "--allow-incomplete"],
                    7200,
                ),
            ):
                status.update(status=name, updated_at=now())
                atomic_json(status_path, status)
                result = subprocess.run(
                    [
                        sys.executable,
                        "scripts/run_logged.py",
                        "--log",
                        ".runtime/logs/" + name + ".log",
                        "--timeout",
                        str(timeout),
                        "--",
                        *command,
                    ],
                    cwd=root,
                    timeout=timeout + 60,
                )
                status["steps"].append({"name": name, "exit_code": result.returncode, "at": now()})
                if result.returncode:
                    raise RuntimeError("Postprocessing failed: " + name + "; original outputs retained")
            status.update(
                status="awaiting_visual_review_and_release_freeze",
                finished_at=now(),
                passed=True,
                formal_results_complete=True,
                engineering_delivery_complete=False,
                next="Inspect all new rendered figures, bind visual-review hashes, run strict collector, build and verify final release",
            )
            atomic_json(status_path, status)
            print(
                "All formal results aggregated; figures generated. Visual review and final release remain.",
                flush=True,
            )
        except BaseException as error:
            status.update(
                status="failed",
                updated_at=now(),
                failure={"type": type(error).__name__, "message": str(error)},
            )
            atomic_json(status_path, status)
            raise


if __name__ == "__main__":
    main()
