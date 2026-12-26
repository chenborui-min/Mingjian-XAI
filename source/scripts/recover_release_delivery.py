"""Finish an interrupted, manifested release and test its actual immutable ZIP.

This host-side recovery preserves the existing payload, original timeout evidence,
frozen algorithms and study results. Post-release evidence stays outside the ZIP.
"""

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from uuid import uuid4

import psutil
from filelock import FileLock

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".runtime/release-delivery-recovery.json"
SOURCE = "96ee81337fa86ef8bb48b9465824be0b640e18598b0a3c7e047b7970e83ae601"


def now():
    return datetime.now(UTC).isoformat(timespec="milliseconds")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def checked_payload(root, candidate):
    root, candidate = root.resolve(), candidate.resolve()
    if candidate.parent != root / ".runtime/release-staging":
        raise ValueError("Recovery payload must be a direct child of project release-staging")
    manifest = read(candidate / "release-manifest.json")
    if (
        sha(candidate / "release-manifest.json")
        != (candidate / "release-manifest.sha256").read_text(encoding="ascii").strip()
    ):
        raise ValueError("Original payload manifest checksum mismatch")
    if (
        manifest["source_hash"] != SOURCE
        or manifest["status"] != "engineering_verified"
        or set(manifest["platforms"]) != {"windows", "linux"}
        or manifest["model_packages"] != 72
        or manifest["credentials_included"]
        or manifest["user_database_included"]
    ):
        raise ValueError("A current, final two-platform 72-model payload is required")
    return manifest


def checked_members(archive):
    """Preflight every member before making a fresh destination directory."""
    seen, members = set(), []
    for info in archive.infolist():
        parts = PurePosixPath(info.filename).parts
        if (
            not parts
            or parts[0] != "mingjian"
            or len(parts) < 2
            or "\\" in info.filename
            or "//" in info.filename
            or "/./" in info.filename
            or any(
                part in {".", ".."} or part.endswith((".", " ")) or any(c in part for c in '<>:"|?*')
                for part in parts
            )
            or stat.S_IFMT(info.external_attr >> 16) == stat.S_IFLNK
            or info.is_dir()
        ):
            raise ValueError("Unsafe or unexpected ZIP member: " + info.filename)
        identity = "/".join(parts).casefold()
        if identity in seen:
            raise ValueError("Duplicate or case-colliding ZIP member")
        seen.add(identity)
        members.append((info, parts))
    return members


def extract_fresh(archive_path, destination):
    if destination.exists():
        raise ValueError("Restoration destination must be completely new")
    with zipfile.ZipFile(archive_path) as archive:
        members = checked_members(archive)
        destination.mkdir(parents=True, exist_ok=False)

        def extract(member):
            info, parts = member
            target = destination.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output, 1024 * 1024)

        with ThreadPoolExecutor(max_workers=8) as pool:
            for _ in pool.map(extract, members, chunksize=16):
                pass
    return destination / "mingjian"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--payload", type=Path, required=True)
    args = parser.parse_args()
    from mingjian.experiments import source_fingerprint

    payload = args.payload.resolve()
    manifest = checked_payload(ROOT, payload)
    assert source_fingerprint() == SOURCE
    original = ROOT / ".runtime/verification/commands/1a17722dbe004c1d8ac35fd4e27f82ed.json"
    interrupted = read(original)
    assert interrupted["exit_code"] == 124 and interrupted["timed_out"]
    assert sha(ROOT / interrupted["log"]) == interrupted["log_sha256"]
    if psutil.pid_exists(28508) and abs(psutil.Process(28508).create_time() - 1793432163.2537484) < 0.01:
        raise RuntimeError("Original builder is still alive; refusing concurrent recovery")
    manifest_sha = sha(payload / "release-manifest.json")
    script_sha = sha(Path(__file__).resolve())
    state = {
        "pid": os.getpid(),
        "created": psutil.Process().create_time(),
        "started_at": now(),
        "source_hash": SOURCE,
        "runner_sha256": script_sha,
        "payload": payload.relative_to(ROOT).as_posix(),
        "manifest_sha256": manifest_sha,
        "original_timeout_command": original.relative_to(ROOT).as_posix(),
        "steps": [],
        "engineering_delivery_complete": False,
    }

    def progress(status, **fields):
        state.update(status=status, updated_at=now(), **fields)
        write(STATE, state)

    def run(name, command):
        assert source_fingerprint() == SOURCE and sha(Path(__file__).resolve()) == script_sha
        assert sha(payload / "release-manifest.json") == manifest_sha
        log = ROOT / ".runtime/logs" / ("final-delivery-" + name + ".log")
        progress(name)
        with log.open("w", encoding="utf-8") as output:
            child = subprocess.Popen(
                command,
                cwd=ROOT,
                env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            progress(name, child_pid=child.pid, child_created=psutil.Process(child.pid).create_time())
            while child.poll() is None:
                try:
                    child.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    progress(name)
        step = {
            "name": name,
            "at": now(),
            "exit_code": child.returncode,
            "log": log.relative_to(ROOT).as_posix(),
            "log_sha256": sha(log),
        }
        state["steps"].append(step)
        progress(name)
        if child.returncode:
            raise RuntimeError(f"{name} failed with exit {child.returncode}; inspect its preserved log")

    with FileLock(ROOT / ".runtime/release-delivery-recovery.lock", timeout=0):
        try:
            run("verify-original-payload", [sys.executable, "scripts/verify_release.py", str(payload)])
            progress("archive-final-zip")
            archive_path = (
                ROOT
                / "deliverables"
                / ("mingjian-" + payload.name + "-recovered-" + uuid4().hex[:8] + ".zip")
            )
            archive_path.parent.mkdir(parents=True, exist_ok=True)
            paths = sorted([*manifest["payload_files"], "release-manifest.json", "release-manifest.sha256"])
            with zipfile.ZipFile(
                archive_path, "x", compression=zipfile.ZIP_STORED, allowZip64=True
            ) as archive:
                for index, name in enumerate(paths):
                    archive.write(payload / name, "mingjian/" + name)
                    if index % 5000 == 0:
                        progress(
                            "archive-final-zip", archived_files=index + 1, archive_files_total=len(paths)
                        )
            archive_sha = sha(archive_path)
            progress(
                "final-zip-created",
                archive=archive_path.relative_to(ROOT).as_posix(),
                archive_sha256=archive_sha,
            )
            build = {
                "at": now(),
                "source_hash": SOURCE,
                "directory": payload.relative_to(ROOT).as_posix(),
                "status": manifest["status"],
                "manifest_sha256": manifest_sha,
                "files": len(manifest["payload_files"]),
                "archive": state["archive"],
                "archive_sha256": archive_sha,
                "recovered_from_timeout": state["original_timeout_command"],
            }
            write(ROOT / ".runtime/verification/release-build.json", build)
            destination = ROOT / ".runtime/release-staging" / ("final-zip-restored-" + uuid4().hex)
            progress(
                "extract-actual-final-zip", restoration_directory=destination.relative_to(ROOT).as_posix()
            )
            restored = extract_fresh(archive_path, destination)
            assert sha(restored / "release-manifest.json") == manifest_sha
            progress("actual-final-zip-extracted", restored_root=restored.relative_to(ROOT).as_posix())
            run("verify-extracted-payload", [sys.executable, "scripts/verify_release.py", str(restored)])
            run(
                "fresh-offline-install",
                [sys.executable, "scripts/restore_offline.py", "--root", str(restored)],
            )
            run(
                "actual-relocation", [sys.executable, "scripts/verify_relocation.py", "--root", str(restored)]
            )
            smoke = read(ROOT / ".runtime/verification/offline-release-restore.json")
            assert smoke["passed"] and smoke["manifest_sha256"] == manifest_sha
            assert smoke["release_status"] == "engineering_verified" and smoke["registered_models"] == 72
            assert len(smoke["cases"]) == 12
            run("final-strict-verification", [sys.executable, "scripts/collect_verification.py"])
            report = read(ROOT / ".runtime/verification/engineering-verification.json")
            assert report["checks_passed"] and len(report["checks"]) == 19
            assert all(check["passed"] for check in report["checks"].values())
            assert (
                sha(archive_path) == archive_sha and sha(restored / "release-manifest.json") == manifest_sha
            )
            receipt = {
                "at": now(),
                "engineering_delivery_complete": True,
                "source_hash": SOURCE,
                "release": build,
                "restored_root": state["restored_root"],
                "restoration": smoke,
                "strict_engineering_checks": 19,
                "strict_report_sha256": sha(ROOT / ".runtime/verification/engineering-verification.json"),
                "execution_steps": state["steps"],
                "recovery_runner_sha256": script_sha,
                "original_timeout_command": state["original_timeout_command"],
                "linux_scope": "Actual prior Linux host-network validation; production bridge not revalidated; final ZIP fresh restoration tested on Windows",
                "numerical_scope": "Ten secondary attention diagnostics uniformly rerun under AVX2,STRICT; original bank primary explanation audit retains4999 successes and1 rejection; online math profile not globally changed",
                "report_and_slides": "deferred_pending_user_engineering_review",
            }
            write(ROOT / "deliverables/final-delivery-receipt.json", receipt)
            write(ROOT / ".runtime/verification/final-delivery.json", receipt)
            progress("engineering_delivery_complete", engineering_delivery_complete=True, finished_at=now())
        except BaseException as error:
            progress("failed", failure=f"{type(error).__name__}: {error}")
            raise


if __name__ == "__main__":
    main()
