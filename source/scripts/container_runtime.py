"""Use a workspace-contained WSL Docker daemon for actual target validation."""

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--setup", action="store_true")
    parser.add_argument("--driver", choices=["vfs", "overlay2"])
    parser.add_argument(
        "--activate",
        action="store_true",
        help="Retain this successfully checked project engine as the default",
    )
    parser.add_argument("--storage", action="store_true", help="Inspect project container volume usage")
    parser.add_argument("--grow-gib", type=int, help="Grow only the verified project-owned loop image")
    parser.add_argument(
        "--stream", action="store_true", help="Stream Docker build stdout into the caller log"
    )
    parser.add_argument("--timeout", type=int, default=7200)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    profile_path = root / ".runtime/container-engine.json"
    profile = json.loads(profile_path.read_text(encoding="utf-8")) if profile_path.exists() else {}
    driver = args.driver or profile.get("driver", "vfs")
    if driver not in {"vfs", "overlay2"}:
        parser.error("Invalid project engine driver")
    linux_root = "/mnt/" + root.drive[0].lower() + root.as_posix()[2:]
    socket = "o.sock" if driver == "overlay2" else "d.sock"
    prefix = "export TASK_ROOT=" + shlex.quote(linux_root) + "\nexport TASK_DRIVER=" + driver + "\n"
    if args.setup:
        script = prefix + (root / "scripts/container-runtime-wsl.sh").read_text(encoding="utf-8")
    elif args.grow_gib:
        if not 32 <= args.grow_gib <= 128:
            parser.error("Container cache capacity must be 32 to 128 GiB")
        script = (
            prefix
            + """set -eu
TASK_VOLUME="$TASK_ROOT/.runtime/services/container-volume.img"
TASK_MOUNT="$TASK_ROOT/.runtime/c"
case "$(realpath "$TASK_VOLUME")" in "$TASK_ROOT/.runtime/services/container-volume.img") ;; *) exit 2 ;; esac
mountpoint -q "$TASK_MOUNT"
test "$(findmnt -no FSTYPE "$TASK_MOUNT")" = ext4
TASK_DEVICE=$(findmnt -no SOURCE "$TASK_MOUNT")
TASK_BACKING=$(losetup -n -O BACK-FILE "$TASK_DEVICE")
test "$(realpath "$TASK_BACKING")" = "$(realpath "$TASK_VOLUME")"
TASK_CURRENT_BYTES=$(stat -c %s "$TASK_VOLUME")
"""
            + f"TASK_NEW_BYTES={args.grow_gib * 1024**3}\n"
            + """test "$TASK_NEW_BYTES" -ge "$TASK_CURRENT_BYTES"
truncate -s "$TASK_NEW_BYTES" "$TASK_VOLUME"
losetup --set-capacity "$TASK_DEVICE"
/sbin/resize2fs "$TASK_DEVICE"
df -h -- "$TASK_MOUNT"
"""
        )
    elif args.storage:
        script = (
            prefix
            + """df -h -- "$TASK_ROOT/.runtime/c"
findmnt -no SOURCE,FSTYPE,TARGET "$TASK_ROOT/.runtime/c"
ps -eo pid,comm,stat,wchan:32 | awk '$2 == "resize2fs" || $2 == "dockerd"'
TASK_PIDFILE="$TASK_ROOT/.runtime/c/dockerd.pid"
if [ "$TASK_DRIVER" = overlay2 ]; then TASK_PIDFILE="$TASK_ROOT/.runtime/c/overlay.pid"; fi
TASK_PID=$(cat "$TASK_PIDFILE")
case "$TASK_PID" in ''|*[!0-9]*) exit 2 ;; esac
ps -p "$TASK_PID" -o args=
ps --ppid "$TASK_PID" -o pid,comm,args || true
"""
        )
    else:
        command = args.command[1:] if args.command[:1] == ["--"] else args.command
        if not command:
            parser.error("Supply Docker arguments or --setup")
        script = (
            prefix
            + """set -eu
export PATH="$TASK_ROOT/.runtime/tools/docker:$PATH"
export DOCKER_HOST="unix://$TASK_ROOT/.runtime/c/__SOCKET__"
export DOCKER_CONFIG="$TASK_ROOT/.runtime/docker-config"
export DOCKER_BUILDKIT=0
cd "$TASK_ROOT"
docker """.replace("__SOCKET__", socket)
            + " ".join(shlex.quote(c) for c in command)
            + "\n"
        )
    result = subprocess.run(
        ["wsl.exe", "-d", "Ubuntu-20.04", "-u", "root", "--exec", "/bin/bash", "-s"],
        input=script.encode(),
        stdout=None if args.stream else subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=args.timeout,
    )
    sys.stdout.reconfigure(encoding="utf-8")
    if result.stdout:
        print(result.stdout.decode("utf-8", "replace"))
    stderr = result.stderr
    if stderr:
        if b"\x00" in stderr[:100]:
            marker = stderr.rfind(b"\x00") + 1
            print(stderr[:marker].decode("utf-16-le", "replace"), file=sys.stderr)
            stderr = stderr[marker:]
        print(stderr.decode("utf-8", "replace"), file=sys.stderr)
    if args.activate and result.returncode == 0:
        temporary = profile_path.with_suffix(".pending.json")
        temporary.write_text(
            json.dumps({"driver": driver, "socket": linux_root + "/.runtime/c/" + socket}), encoding="utf-8"
        )
        temporary.replace(profile_path)
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
