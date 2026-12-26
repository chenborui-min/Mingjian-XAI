"""Restore a fresh Windows CPU environment using only the verified wheelhouse."""

import os
import subprocess
import sys
import time
from pathlib import Path

from mingjian.common import atomic_json, file_hash, now
from mingjian.experiments import source_fingerprint


def main():
    root = Path(__file__).resolve().parents[1]
    environment = root / ".runtime/clean-venv"
    marker = environment / "mingjian-clean-environment.json"
    python = environment / "Scripts/python.exe"
    if environment.exists() and not marker.exists():
        raise RuntimeError("Existing directory is not owned by this clean-install verifier")
    report = {
        "started_at": now(),
        "source_hash": source_fingerprint(),
        "lock_sha256": file_hash(root / "requirements-windows-cpu-lock.txt"),
        "offline_install": True,
        "environment": environment.relative_to(root).as_posix(),
        "steps": [],
    }
    report_path = root / ".runtime/verification/clean-install-windows.json"
    env = {
        **os.environ,
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PIP_NO_INDEX": "1",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PIP_CACHE_DIR": str(root / ".cache/pip"),
        "TEMP": str(root / ".cache/tmp"),
        "TMP": str(root / ".cache/tmp"),
        **{k: "4" for k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS")},
        "MINGJIAN_TRAINING_DEVICE": "cpu",
    }

    def run(name, command, timeout=900):
        started = time.monotonic()
        log = root / ".runtime/logs" / ("clean-" + name + ".log")
        with log.open("w", encoding="utf-8") as stream:
            result = subprocess.run(
                command,
                cwd=root,
                env=env,
                stdout=stream,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        report["steps"].append(
            {
                "name": name,
                "exit_code": result.returncode,
                "seconds": time.monotonic() - started,
                "log": log.relative_to(root).as_posix(),
                "log_sha256": file_hash(log),
            }
        )
        atomic_json(report_path, report)
        if result.returncode:
            raise RuntimeError("Clean environment failed: " + name + "; inspect " + str(log))
        print(name, "PASS", flush=True)

    if not python.exists():
        environment.mkdir(parents=True, exist_ok=True)
        atomic_json(marker, {"created_at": now(), "purpose": "isolated offline verification"})
        run("venv", [sys.executable, "-m", "venv", str(environment)])
    run(
        "offline-dependencies",
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--no-index",
            "--find-links",
            str(root / ".cache/wheels-windows"),
            "-r",
            "requirements-windows-cpu-lock.txt",
        ],
    )
    run(
        "editable-project",
        [str(python), "-m", "pip", "install", "--no-index", "--no-deps", "--no-build-isolation", "-e", "."],
    )
    run("dependency-consistency", [str(python), "-m", "pip", "check"])
    run(
        "backend",
        [
            str(python),
            "-m",
            "pytest",
            "backend/tests",
            "-q",
            "--junitxml=.runtime/verification/backend-clean-junit.xml",
        ],
        1200,
    )
    run(
        "model-portability",
        [
            str(python),
            "scripts/verify_portability.py",
            "verify",
            ".runtime/verification/portability-reference.json",
            "--output",
            ".runtime/verification/model-portability-clean-windows.json",
        ],
    )
    run("installed-packages", [str(python), "-m", "pip", "list", "--format=json"])
    report.update(passed=True, finished_at=now())
    if source_fingerprint() != report["source_hash"]:
        raise RuntimeError("Backend source changed during clean environment validation")
    atomic_json(report_path, report)
    print("Fresh Windows CPU environment verified without network package installation", flush=True)


if __name__ == "__main__":
    main()
