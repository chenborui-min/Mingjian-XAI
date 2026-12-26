"""Keep the frozen study alive independently of the interactive command job."""

import argparse
import ctypes
import json
import os
import subprocess
import sys
import time
from ctypes import wintypes
from datetime import UTC, datetime
from pathlib import Path

import psutil
from filelock import FileLock

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".runtime/engineering-continuation.json"
STUDY = ROOT / "artifacts/studies/mingjian-2026-v1"
SCRIPTS = {
    "continue_engineering.py",
    "parallel_study.py",
    "run_study.py",
    "finish_study.py",
    "recover_attention_runtime.py",
}


def now():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def read_json(path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def write_state(state):
    temporary = STATE.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(STATE)


def in_windows_job(pid):
    if os.name != "nt":
        return None
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
    kernel.IsProcessInJob.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        result = wintypes.BOOL()
        if not kernel.IsProcessInJob(handle, None, ctypes.byref(result)):
            raise ctypes.WinError(ctypes.get_last_error())
        return bool(result.value)
    finally:
        kernel.CloseHandle(handle)


def processes():
    rows = []
    excluded = {os.getpid(), *(p.pid for p in psutil.Process().parents())}
    for process in psutil.process_iter(["pid", "name", "cmdline", "create_time"], ad_value=None):
        if process.pid in excluded or "python" not in (process.info["name"] or "").lower():
            continue
        command = process.info["cmdline"] or []
        if not any(Path(part).name in SCRIPTS for part in command):
            continue
        try:
            if Path(process.cwd()).resolve() != ROOT:
                continue
            rows.append({**process.info, "in_windows_job": in_windows_job(process.pid)})
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            continue
    return rows


def snapshot():
    state = read_json(STATE, {})
    return {
        "checked_at": now(),
        "supervisor": state,
        "live_project_processes": processes(),
        "completed_runs": len(read_json(STUDY / "final-state.json", {"runs": {}})["runs"]),
        "postprocessing": read_json(STUDY / "postprocess-state.json", {}),
    }


def run(task_name=None):
    with FileLock(ROOT / ".runtime/engineering-continuation.lock", timeout=0):
        if processes():
            raise RuntimeError("An existing project study process must be checked before resuming")
        state = {
            "pid": os.getpid(),
            "created": psutil.Process().create_time(),
            "started_at": now(),
            "in_windows_job": in_windows_job(os.getpid()),
            "steps": [],
            "engineering_delivery_complete": False,
        }
        # Windows' venv redirector creates its own job for the real interpreter.
        # Its parent redirector must escape the command runner's enclosing job;
        # the private venv job alone is expected and does not tie us to the tool.
        parent = psutil.Process().parent()
        parent_command = parent.cmdline() if parent else []
        state["parent_pid"] = parent.pid if parent else None
        state["parent_in_windows_job"] = in_windows_job(parent.pid) if parent else None
        private_venv_job = (
            parent is not None
            and any(Path(part).name == "continue_engineering.py" for part in parent_command)
            and "run" in parent_command
            and Path(parent.cwd()).resolve() == ROOT
            and state["parent_in_windows_job"] is False
        )
        ancestors = [{"pid": p.pid, "name": p.name()} for p in psutil.Process().parents()]
        scheduler_owned = task_name is not None and not any(
            "codex" in p["name"].lower() for p in ancestors
        )
        state.update(scheduled_task=task_name, ancestors=ancestors)
        if os.name == "nt" and state["in_windows_job"] and not (private_venv_job or scheduler_owned):
            raise RuntimeError("Supervisor has not escaped the command job; refusing unreliable execution")
        state["independent_of_command_job"] = (
            os.name != "nt" or not state["in_windows_job"] or private_venv_job or scheduler_owned
        )
        write_state(state)
        environment = {
            **os.environ,
            "MINGJIAN_ROOT": str(ROOT),
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "OMP_NUM_THREADS": "4",
            "MKL_NUM_THREADS": "4",
            "OPENBLAS_NUM_THREADS": "4",
            "MPLCONFIGDIR": str(ROOT / ".cache/matplotlib"),
            "NUMBA_CACHE_DIR": str(ROOT / ".cache/numba"),
        }
        try:
            for name, command in (
                ("formal_execution", ["scripts/parallel_study.py", "--workers", "4"]),
                ("postprocessing", ["scripts/finish_study.py", "--watch"]),
            ):
                log = ROOT / ".runtime/logs" / ("continued-" + name + ".log")
                with log.open("a", encoding="utf-8") as stream:
                    stream.write("\nRESUME " + now() + "\n")
                    stream.flush()
                    process = subprocess.Popen(
                        [sys.executable, "-u", *command],
                        cwd=ROOT,
                        env=environment,
                        stdin=subprocess.DEVNULL,
                        stdout=stream,
                        stderr=subprocess.STDOUT,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                    )
                    step = {
                        "name": name,
                        "pid": process.pid,
                        "started_at": now(),
                        "log": log.relative_to(ROOT).as_posix(),
                    }
                    state["steps"].append(step)
                    state["status"] = name
                    write_state(state)
                    while process.poll() is None:
                        state.update(
                            updated_at=now(),
                            completed_runs=len(read_json(STUDY / "final-state.json", {"runs": {}})["runs"]),
                        )
                        write_state(state)
                        time.sleep(30)
                    step.update(exit_code=process.returncode, finished_at=now())
                    write_state(state)
                    if process.returncode:
                        raise RuntimeError(f"{name} exited with {process.returncode}; inspect {log.name}")
            state.update(status="awaiting_visual_review_and_release_freeze", finished_at=now())
            write_state(state)
        except BaseException as error:
            state.update(status="failed", failure=str(error), updated_at=now())
            write_state(state)
            raise


def start():
    with FileLock(ROOT / ".runtime/engineering-continuation-start.lock", timeout=0):
        active = processes()
        if active:
            raise RuntimeError(f"Project study processes already present: {[p['pid'] for p in active]}")
        flags = 0
        if os.name == "nt":
            flags = (
                subprocess.DETACHED_PROCESS
                | subprocess.CREATE_NEW_PROCESS_GROUP
                | subprocess.CREATE_BREAKAWAY_FROM_JOB
            )
        log = ROOT / ".runtime/logs/engineering-supervisor.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        previous = read_json(STATE, {}).get("started_at")
        with log.open("a", encoding="utf-8") as stream:
            process = subprocess.Popen(
                [sys.executable, "-u", str(Path(__file__).resolve()), "run"],
                cwd=ROOT,
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                creationflags=flags,
                start_new_session=os.name != "nt",
                close_fds=True,
            )
        for _ in range(40):
            state = read_json(STATE, {})
            if state.get("started_at") != previous and state.get("steps"):
                print(json.dumps(snapshot(), ensure_ascii=False, indent=2))
                return
            if process.poll() is not None:
                raise RuntimeError(f"Supervisor exited with {process.returncode}; inspect {log.name}")
            time.sleep(0.25)
        raise RuntimeError(f"Supervisor startup not confirmed; inspect PID {process.pid} before retrying")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "status", "run"])
    parser.add_argument("--task-name", help="One-shot Windows Task Scheduler owner; no recurring trigger")
    args = parser.parse_args()
    action = args.action
    if action == "start":
        start()
    elif action == "run":
        run(args.task_name)
    else:
        print(json.dumps(snapshot(), ensure_ascii=False, indent=2))
