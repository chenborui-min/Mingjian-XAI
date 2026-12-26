"""Create a closed CPython3.12 CPU wheelhouse with target marker checks."""

import argparse
import email
import os
import subprocess
import sys
import zipfile
from pathlib import Path

from mingjian.common import atomic_json, file_hash
from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", choices=["linux", "windows"], default="linux")
    args = parser.parse_args()
    windows = args.target == "windows"
    root = Path(__file__).resolve().parents[1]
    output = root / (".cache/wheels-windows" if windows else ".cache/wheels-linux")
    output.mkdir(parents=True, exist_ok=True)
    env = {
        **os.environ,
        "PIP_CACHE_DIR": str(root / ".cache/pip"),
        "TEMP": str(root / ".cache/tmp"),
        "TMP": str(root / ".cache/tmp"),
        "PYTHONIOENCODING": "utf-8",
    }
    base = [
        sys.executable,
        "-m",
        "pip",
        "download",
        "--no-deps",
        "--only-binary=:all:",
        "--python-version",
        "3.12",
        "--implementation",
        "cp",
        "--abi",
        "cp312",
        "--abi",
        "abi3",
        "--dest",
        str(output),
    ]
    if windows:
        base.extend(["--platform", "win_amd64"])
    else:
        for minor in range(41, 16, -1):
            base.extend(["--platform", f"manylinux_2_{minor}_x86_64"])
        for tag in ("manylinux2014_x86_64", "manylinux2010_x86_64", "linux_x86_64"):
            base.extend(["--platform", tag])

    def download(requirements, index):
        if requirements:
            subprocess.run(
                [*base, "--index-url", index, *requirements], cwd=root, env=env, check=True, timeout=1200
            )

    pins = [
        Requirement(line)
        for line in (root / "requirements-lock.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    # Lime's release is a pure-Python sdist; build its universal wheel locally.
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "wheel",
            "--no-deps",
            "lime==0.2.0.1",
            "--wheel-dir",
            str(output),
            "--index-url",
            "https://pypi.tuna.tsinghua.edu.cn/simple",
        ],
        cwd=root,
        env=env,
        check=True,
        timeout=300,
    )
    download(
        [str(p) for p in pins if canonicalize_name(p.name) not in {"torch", "lime"}],
        "https://pypi.tuna.tsinghua.edu.cn/simple",
    )
    download(["wheel"], "https://pypi.tuna.tsinghua.edu.cn/simple")
    download(["torch==2.14.1+cpu"], "https://download.pytorch.org/whl/cpu")
    target = {
        **default_environment(),
        "os_name": "nt" if windows else "posix",
        "sys_platform": "win32" if windows else "linux",
        "platform_system": "Windows" if windows else "Linux",
        "platform_machine": "AMD64" if windows else "x86_64",
        "python_version": "3.12",
        "python_full_version": "3.12.14",
        "implementation_name": "cpython",
        "platform_python_implementation": "CPython",
        "extra": "",
    }
    records = {}
    for _ in range(8):
        records = {}
        for file in output.glob("*.whl"):
            with zipfile.ZipFile(file) as archive:
                metadata = next(name for name in archive.namelist() if name.endswith(".dist-info/METADATA"))
                description = email.message_from_bytes(archive.read(metadata))
            name = canonicalize_name(description["Name"])
            records[name] = {
                "name": description["Name"],
                "version": description["Version"],
                "file": file.name,
                "sha256": file_hash(file),
                "requires": description.get_all("Requires-Dist") or [],
            }
        missing = {}
        for package in records.values():
            for text in package["requires"]:
                required = Requirement(text)
                if required.marker and not required.marker.evaluate(target):
                    continue
                name = canonicalize_name(required.name)
                if name not in records:
                    missing[name] = required.name + str(required.specifier)
                elif required.specifier and not required.specifier.contains(records[name]["version"]):
                    raise RuntimeError(
                        f"{args.target} target dependency conflict: {package['name']} requires {required}; locked {records[name]['version']}"
                    )
        if not missing:
            break
        print(args.target + "-specific dependencies:", list(missing.values()), flush=True)
        download(list(missing.values()), "https://pypi.tuna.tsinghua.edu.cn/simple")
    else:
        raise RuntimeError("Target dependency graph did not close")
    lock = (
        f"# Verified dependency graph for {args.target} x86_64 / CPython3.12 / CPU torch.\n"
        + "\n".join(f"{r['name']}=={r['version']}" for _, r in sorted(records.items()))
        + "\n"
    )
    lock_name = "requirements-windows-cpu-lock.txt" if windows else "requirements-linux-lock.txt"
    (root / lock_name).write_text(lock, encoding="utf-8")
    atomic_json(
        output / "wheelhouse-manifest.json",
        {
            "target": target,
            "packages": records,
            "note": "graph checked from actual wheel metadata; installation and runtime validation are separate checks",
        },
    )
    print(args.target, "wheelhouse dependency graph verified:", len(records), "packages", flush=True)


if __name__ == "__main__":
    main()
