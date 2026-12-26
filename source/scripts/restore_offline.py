"""Install a relocated release without network access or transferred accounts."""

import argparse
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from verify_release import verify


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    root = args.root.resolve()
    manifest = verify(root)
    if sys.version_info[:2] != (3, 12):
        parser.error("Use Python 3.12 for the platform locks")
    target = "windows" if os.name == "nt" else "linux"
    wheels = root / "offline" / ("wheels-" + target)
    lock = "requirements-windows-cpu-lock.txt" if os.name == "nt" else "requirements-linux-lock.txt"
    environment = root / ".venv"
    marker = environment / "mingjian-offline-environment.json"
    if environment.exists() and not marker.exists():
        raise RuntimeError("Existing virtual environment is not owned by this offline installer")
    python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    logs = root / ".runtime/logs"
    logs.mkdir(parents=True, exist_ok=True)
    temporary = root / ".cache/tmp"
    temporary.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "PIP_NO_INDEX": "1",
        "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        "PIP_CACHE_DIR": str(root / ".cache/pip"),
        "TEMP": str(temporary),
        "TMP": str(temporary),
        "MINGJIAN_ROOT": str(root),
        "MINGJIAN_DATABASE_URL": "sqlite:///.runtime/mingjian.db",
        "MINGJIAN_EXECUTOR": "local",
        "MINGJIAN_TRAINING_DEVICE": "cpu",
        "PYTHONUTF8": "1",
        **{name: "4" for name in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS")},
    }
    steps = []

    def run(name, command):
        log = logs / ("offline-" + name + ".log")
        with log.open("w", encoding="utf-8") as stream:
            result = subprocess.run(
                command,
                cwd=root,
                env=env,
                stdout=stream,
                stderr=subprocess.STDOUT,
                timeout=1800,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        steps.append({"name": name, "exit_code": result.returncode, "log": log.relative_to(root).as_posix()})
        if result.returncode:
            raise RuntimeError("Offline installation failed: " + name + "; see " + str(log))
        print(name, "PASS", flush=True)

    if not python.exists():
        environment.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({"purpose": "project-local offline CPU restore"}), encoding="utf-8")
        run("venv", [sys.executable, "-m", "venv", str(environment)])
    run(
        "dependencies",
        [str(python), "-m", "pip", "install", "--no-index", "--find-links", str(wheels), "-r", lock],
    )
    run(
        "project",
        [str(python), "-m", "pip", "install", "--no-index", "--no-deps", "--no-build-isolation", "-e", "."],
    )
    run("pip-check", [str(python), "-m", "pip", "check"])
    run("initialize", [str(python), "-m", "mingjian.cli", "init"])
    run(
        "registry",
        [str(python), "scripts/registry_transfer.py", "import", "offline/registry.json", "--publish"],
    )
    output = {
        "at": datetime.now(UTC).isoformat(),
        "passed": True,
        "steps": steps,
        "source_hash": manifest["source_hash"],
        "offline_install": True,
        "platform": target,
        "transferred_credentials": False,
        "release_status": manifest["status"],
    }
    (root / ".runtime/offline-restore.json").write_text(json.dumps(output, indent=2), encoding="utf-8")
    print(
        "Ready. Start the service with scripts/start.ps1 (Windows). Fresh account details: .runtime/credentials.json"
    )


if __name__ == "__main__":
    main()
