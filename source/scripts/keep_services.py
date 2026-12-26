"""Keep project-owned local services in the one-shot service task's lifetime."""

import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import psutil
from filelock import FileLock
from manage import matching, read_state

ROOT = Path(__file__).resolve().parents[1]


def main():
    status_path = ROOT / ".runtime/engineering-services.json"
    log_path = ROOT / ".runtime/logs/engineering-services.log"
    status = {"pid": os.getpid(), "created": psutil.Process().create_time(), "status": "starting"}

    def save():
        status["updated_at"] = datetime.now(UTC).isoformat(timespec="milliseconds")
        temporary = status_path.with_suffix(".tmp")
        temporary.write_text(json.dumps(status, indent=2), encoding="utf-8")
        temporary.replace(status_path)

    with FileLock(ROOT / ".runtime/engineering-services.lock", timeout=0):
        try:
            save()
            with log_path.open("a", encoding="utf-8") as output:
                subprocess.run(
                    [sys.executable, "scripts/manage.py", "start"],
                    cwd=ROOT,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                    timeout=180,
                    check=True,
                )
            while True:
                services = read_state()
                status["services"] = {
                    name: {**record, "alive": matching(record) is not None}
                    for name, record in services.items()
                }
                if set(services) != {"api", "worker"} or not all(
                    item["alive"] for item in status["services"].values()
                ):
                    raise RuntimeError("A managed local service exited; inspect logs before restarting")
                status["status"] = "running"
                save()
                time.sleep(30)
        except BaseException as error:
            status.update(status="failed_or_stopped", failure=str(error))
            save()
            raise


if __name__ == "__main__":
    main()
