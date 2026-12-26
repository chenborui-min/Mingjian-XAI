"""Start isolated project-local PostgreSQL/Redis binaries in an existing WSL."""

import argparse
import json
import secrets
import shlex
import subprocess
import sys

from mingjian.common import atomic_json
from mingjian.config import settings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["start", "stop", "status", "lock"])
    parser.add_argument("--distribution", default="Ubuntu-20.04")
    args = parser.parse_args()
    root = settings().root
    service_root = root / ".runtime/services"
    service_root.mkdir(parents=True, exist_ok=True)
    credentials = service_root / "credentials.json"
    if not credentials.exists():
        atomic_json(credentials, {"postgres_password": secrets.token_urlsafe(32)})
    secret = json.loads(credentials.read_text(encoding="utf-8"))
    (service_root / "postgres-password.txt").write_text(secret["postgres_password"] + "\n", encoding="utf-8")
    linux_root = "/mnt/" + root.drive[0].lower() + root.as_posix()[2:]
    if args.action == "start":
        volume_script = (
            "export TASK_ROOT="
            + shlex.quote(linux_root)
            + "\n"
            + (root / "scripts/services-volume-wsl.sh").read_text(encoding="utf-8")
        )
        volume = subprocess.run(
            ["wsl.exe", "-d", args.distribution, "-u", "root", "--exec", "/bin/bash", "-s"],
            input=volume_script.encode(),
            capture_output=True,
            timeout=120,
        )
        if volume.returncode:
            sys.stderr.buffer.write(volume.stderr)
            raise SystemExit(volume.returncode)
    script = (
        "export TASK_ROOT="
        + shlex.quote(linux_root)
        + "\n"
        + (root / "scripts/services-wsl.sh").read_text(encoding="utf-8")
    )
    result = subprocess.run(
        ["wsl.exe", "-d", args.distribution, "--exec", "/bin/bash", "-s", "--", args.action],
        input=script.encode(),
        capture_output=True,
        timeout=180,
    )
    sys.stdout.reconfigure(encoding="utf-8")
    print(result.stdout.decode("utf-8", "replace"))
    # WSL may prepend a UTF-16 diagnostic; retain raw stderr for troubleshooting.
    (service_root / "wsl-last-stderr.log").write_bytes(result.stderr)
    if result.returncode:
        print(result.stderr.decode("utf-8", "replace"))
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
