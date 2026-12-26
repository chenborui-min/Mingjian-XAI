"""Load verified local archives and exercise the actual container runtime."""

import subprocess
import sys
import time
from pathlib import Path

from mingjian.common import atomic_json, file_hash, now


def main():
    root = Path(__file__).resolve().parents[1]
    linux_root = "/mnt/" + root.drive[0].lower() + root.as_posix()[2:]
    entries = []
    for archive in sorted((root / ".runtime/container-images").glob("*.tar")):
        path = linux_root + "/" + archive.relative_to(root).as_posix()
        started = time.monotonic()
        subprocess.run(
            [sys.executable, "scripts/container_runtime.py", "--timeout", "600", "--", "load", "-i", path],
            cwd=root,
            check=True,
        )
        entries.append(
            {
                "archive": archive.relative_to(root).as_posix(),
                "sha256": file_hash(archive),
                "bytes": archive.stat().st_size,
                "seconds": time.monotonic() - started,
            }
        )
        atomic_json(
            root / ".runtime/verification/container-image-imports.json", {"at": now(), "images": entries}
        )
    subprocess.run(
        [
            sys.executable,
            "scripts/container_runtime.py",
            "--timeout",
            "60",
            "--",
            "run",
            "--rm",
            "--network",
            "none",
            "hello-world",
        ],
        cwd=root,
        check=True,
    )


if __name__ == "__main__":
    main()
