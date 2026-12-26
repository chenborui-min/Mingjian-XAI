"""Monitor a local command, preserve raw output and record its actual exit code."""

import argparse
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psutil
from mingjian.common import atomic_bytes, atomic_json, file_hash, now


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", required=True)
    parser.add_argument("--timeout", type=int, default=7200)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("A command is required")
    root = Path(__file__).resolve().parents[1]
    output = root / args.log
    output.parent.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    report = {"at": now(), "log": output.relative_to(root).as_posix(), "timeout_seconds": args.timeout}
    with output.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            command,
            cwd=root,
            env={
                **os.environ,
                "PYTHONUTF8": "1",
                "PYTHONIOENCODING": "utf-8",
                "OMP_NUM_THREADS": "4",
                "MKL_NUM_THREADS": "4",
                "OPENBLAS_NUM_THREADS": "4",
            },
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            code = process.wait(timeout=args.timeout)
        except subprocess.TimeoutExpired:
            owner = psutil.Process(process.pid)
            children = owner.children(recursive=True)
            for child in reversed(children):
                try:
                    child.terminate()
                except psutil.NoSuchProcess:
                    pass
            owner.terminate()
            _, alive = psutil.wait_procs([*children, owner], timeout=5)
            for child in alive:
                child.kill()
            code = 124
            report["timed_out"] = True
    identity = uuid.uuid4().hex
    immutable = root / ".runtime/verification/commands" / (identity + ".log")
    atomic_bytes(immutable, output.read_bytes())
    report.update(
        exit_code=code,
        seconds=time.monotonic() - start,
        log_sha256=file_hash(immutable),
        working_log=report["log"],
        log=immutable.relative_to(root).as_posix(),
    )
    atomic_json(immutable.with_suffix(".json"), report)
    print(f"Command exit={code}; log={report['log']}; elapsed={report['seconds']:.1f}s", flush=True)
    if code:
        print("\n".join(output.read_text(encoding="utf-8", errors="replace").splitlines()[-35:]))
    raise SystemExit(code)


if __name__ == "__main__":
    main()
