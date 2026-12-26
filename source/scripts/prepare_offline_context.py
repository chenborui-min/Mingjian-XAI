"""Curate an offline build context; never send credentials or runtime data."""

import argparse
import os
import shutil
from pathlib import Path

from mingjian.common import atomic_json, file_hash
from mingjian.experiments import source_fingerprint


def link_or_copy(source, target):
    source, target = Path(source), Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if file_hash(target) != file_hash(source):
            raise RuntimeError("Existing context dependency differs")
        return str(target)
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)
    return str(target)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--context", default=".runtime/b")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    source_hash = source_fingerprint()
    context = (root / args.context).resolve()
    if not context.is_relative_to(root / ".runtime"):
        raise RuntimeError("Offline context must stay inside project .runtime")
    if (context / "build-context.json").exists():
        previous = __import__("json").loads((context / "build-context.json").read_text(encoding="utf-8"))
        if previous["source_hash"] != source_hash:
            raise RuntimeError("Existing offline context has another source version; choose a new context")
    context.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns(
        "__pycache__", "*.pyc", "node_modules", "dist", "test-results", "playwright-report"
    )
    for directory in ("backend", "scripts", "configs"):
        shutil.copytree(root / directory, context / "source" / directory, dirs_exist_ok=True, ignore=ignore)
    for name in ("pyproject.toml", "alembic.ini", "requirements-linux-lock.txt"):
        shutil.copy2(root / name, context / "source" / name)
    shutil.copytree(root / "frontend", context / "frontend", dirs_exist_ok=True, ignore=ignore)
    for package in (root / ".cache/wheels-linux").glob("*.whl"):
        link_or_copy(package, context / "wheels" / package.name)
    for package in (root / ".cache/debs").glob("*.deb"):
        link_or_copy(package, context / "debs" / package.name)
    shutil.copytree(
        root / ".cache/npm/_cacache",
        context / "npm-cache/_cacache",
        dirs_exist_ok=True,
        copy_function=link_or_copy,
    )
    shutil.copy2(root / "Dockerfile.offline", context / "Dockerfile")
    if source_fingerprint() != source_hash:
        raise RuntimeError("Source changed while creating build context")
    atomic_json(
        context / "build-context.json",
        {
            "source_hash": source_hash,
            "linux_lock_sha256": file_hash(root / "requirements-linux-lock.txt"),
            "frontend_lock_sha256": file_hash(root / "frontend/package-lock.json"),
            "dockerfile_sha256": file_hash(root / "Dockerfile.offline"),
            "credential_files_included": False,
            "data_and_models_included": False,
        },
    )
    print("Prepared offline context:", context, flush=True)


if __name__ == "__main__":
    main()
