"""Curate a small source overlay on the actually built offline CPU base image."""

import json
import shutil
import tarfile
from pathlib import Path

from mingjian.common import atomic_json, digest, file_hash
from mingjian.experiments import source_fingerprint


def main():
    root = Path(__file__).resolve().parents[1]
    base = root / ".runtime/container-images/mingjian-base-21b.tar"
    with tarfile.open(base) as archive:
        manifest = json.loads(archive.extractfile("manifest.json").read())
        entry = next(row for row in manifest if "mingjian-xai:local" in row["RepoTags"])
        base_id = Path(entry["Config"]).name.removesuffix(".json")
        if len(base_id) != 64:
            raise RuntimeError("Unexpected base image identity")
    files = {}
    for folder in ("backend", "scripts", "configs", "frontend/dist"):
        for path in (root / folder).rglob("*"):
            if (
                path.is_file()
                and not any(p == "__pycache__" or p.endswith(".egg-info") for p in path.parts)
                and path.suffix != ".pyc"
            ):
                files[path.relative_to(root).as_posix()] = file_hash(path)
    if "frontend/dist/index.html" not in files:
        raise RuntimeError("Build the current frontend first")
    identity = digest({"files": files, "base_image": base_id})
    context = root / ".runtime" / ("p-" + identity[:16])
    for relative in files:
        target = context / "application" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / relative, target)
    (context / "Dockerfile").write_text(
        "FROM mingjian-xai:local\nUSER root\nCOPY application/ /app/\n"
        "RUN chmod -R go-w /app/backend /app/scripts /app/configs /app/frontend\nUSER appuser\n",
        encoding="utf-8",
    )
    copied = {
        p.relative_to(context / "application").as_posix(): file_hash(p)
        for p in (context / "application").rglob("*")
        if p.is_file()
    }
    if copied != files:
        raise RuntimeError("Verified image context snapshot changed during copying")
    record = {
        "context": context.relative_to(root).as_posix(),
        "base_image_id": "sha256:" + base_id,
        "base_archive_sha256": file_hash(base),
        "source_hash": source_fingerprint(),
        "source_files": files,
        "dockerfile_sha256": file_hash(context / "Dockerfile"),
        "credential_files_included": False,
        "data_and_models_included": False,
        "purpose": "source update on offline dependencies; full rebuild recipe remains Dockerfile.offline",
    }
    atomic_json(context / "context-manifest.json", record)
    atomic_json(root / ".runtime/verified-image-context.json", record)
    print("Prepared verified source image context:", record["context"], flush=True)


if __name__ == "__main__":
    main()
