"""Manage only checksum-associated, project-owned local API/worker processes."""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import psutil

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".runtime/processes.json"


def matching(record):
    try:
        process = psutil.Process(record["pid"])
        if abs(process.create_time() - record["created"]) > 0.05:
            return None
        if Path(process.cwd()).resolve() != ROOT:
            return None
        command = process.cmdline()
        if "mingjian.cli" not in command:
            return None
        return process
    except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
        return None


def read_state():
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "stop", "status"])
    arguments = parser.parse_args()
    state = read_state()
    if arguments.action == "status":
        print(
            json.dumps(
                {name: {**row, "alive": matching(row) is not None} for name, row in state.items()}, indent=2
            )
        )
        return
    if arguments.action == "stop":
        for name, record in state.items():
            process = matching(record)
            if process:
                children = process.children(recursive=True)
                for child in reversed(children):
                    child.terminate()
                process.terminate()
                _, alive = psutil.wait_procs([*children, process], timeout=8)
                for remaining in alive:
                    remaining.kill()
                print(f"Stopped project-owned {name}")
        STATE.unlink(missing_ok=True)
        return
    log_dir = ROOT / ".runtime/logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    (ROOT / ".cache/tmp").mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "MINGJIAN_ROOT": str(ROOT), "PYTHONPATH":str(ROOT/"backend/src"), "PROCESSOR_ARCHITECTURE":"AMD64",
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "MPLCONFIGDIR": str(ROOT / ".cache/matplotlib"),
        "NUMBA_CACHE_DIR": str(ROOT / ".cache/numba"),
        "MLFLOW_DISABLE_AGENT_HINT": "1",
        "TEMP": str(ROOT / ".cache/tmp"),
        "TMP": str(ROOT / ".cache/tmp"),
        "OMP_NUM_THREADS": "4",
        "MKL_NUM_THREADS": "4",
        "OPENBLAS_NUM_THREADS": "4",
    }
    subprocess.run([sys.executable, "-m", "mingjian.cli", "init"], cwd=ROOT, env=env, check=True)
    for name, command in (("api", ["serve"]), ("worker", ["worker"])):
        if name in state and matching(state[name]):
            print(f"{name} already running")
            continue
        with (log_dir / f"launcher-{name}.log").open("a", encoding="utf-8") as output:
            flags = (
                subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            )
            child = subprocess.Popen(
                [sys.executable, "-m", "mingjian.cli", *command],
                cwd=ROOT,
                env=env,
                stdout=output,
                stderr=output,
                creationflags=flags,
                start_new_session=os.name != "nt",
            )
            state[name] = {
                "pid": child.pid,
                "created": psutil.Process(child.pid).create_time(),
                "command": command,
            }
    STATE.write_text(json.dumps(state, indent=2), encoding="utf-8")
    from mingjian.config import settings

    url = f"http://127.0.0.1:{settings().port}"
    for _ in range(50):
        try:
            if httpx.get(url + "/api/v1/health", timeout=1).status_code == 200:
                print(f"Ready: {url}\nCredentials: {ROOT / '.runtime/credentials.json'}")
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.4)
    raise SystemExit("Service did not become healthy. Inspect .runtime/logs/launcher-api.log")


if __name__ == "__main__":
    main()
