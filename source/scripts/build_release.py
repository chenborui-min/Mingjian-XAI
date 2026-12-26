"""Curate a relocatable offline payload without private runtime state."""

import argparse
import json
import shutil
import subprocess
import sys
import zipfile
from email.parser import Parser
from pathlib import Path

from mingjian.common import atomic_json, file_hash, now
from mingjian.experiments import source_fingerprint


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--preview", action="store_true", help="Explicitly incomplete engineering snapshot")
    parser.add_argument("--platform", choices=["windows", "linux", "both"], default="both")
    parser.add_argument("--archive", action="store_true")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    source = source_fingerprint()
    if not args.preview:
        report = json.loads(
            (root / ".runtime/verification/engineering-verification.json").read_text(encoding="utf-8")
        )
        if report["source_hash"] != source or not all(
            v["passed"] for k, v in report["checks"].items() if k != "offline_release_restore"
        ):
            raise RuntimeError("All other current engineering checks must pass before final packaging")
    identity = now().replace(":", "").replace("+", "_").replace(".", "-")
    target = root / ".runtime/release-staging" / (source[:16] + "-" + identity)
    target.mkdir(parents=True, exist_ok=False)
    payload = {}

    def copy(path, relative=None):
        path = Path(path)
        path = root / path if not path.is_absolute() else path
        relative = relative or path.relative_to(root).as_posix()
        destination = (target / relative).resolve()
        if not destination.is_relative_to(target.resolve()) or not path.resolve().is_relative_to(root):
            raise RuntimeError("Release path escapes project/payload")
        if any(p in {"__pycache__", "node_modules", ".git"} or p.endswith(".egg-info") for p in path.parts):
            return
        if path.suffix in {".pyc", ".pyo"}:
            return
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
        payload[relative] = file_hash(destination)

    def tree(path):
        for file in (root / path).rglob("*"):
            if file.is_file():
                copy(file)

    for directory in (
        "backend",
        "frontend/src",
        "frontend/e2e",
        "frontend/dist",
        "scripts",
        "configs",
        "docs",
    ):
        tree(directory)
    for name in (
        "README.md",
        "pyproject.toml",
        "alembic.ini",
        "requirements-lock.txt",
        "requirements-linux-lock.txt",
        "requirements-windows-cpu-lock.txt",
        "compose.yaml",
        "compose.validation-host.yaml",
        "Dockerfile",
        "Dockerfile.offline",
        ".env.example",
        "frontend/package.json",
        "frontend/package-lock.json",
        "frontend/playwright.config.ts",
        "frontend/tsconfig.json",
        "frontend/vite.config.ts",
        "frontend/index.html",
    ):
        if (root / name).is_file():
            copy(name)
    for file in root.glob("第59题_*.md"):
        copy(file)
    subprocess.run(
        [sys.executable, "scripts/registry_transfer.py", "export", str(target / "offline/registry.json")],
        cwd=root,
        check=True,
    )
    registry = json.loads((target / "offline/registry.json").read_text(encoding="utf-8"))
    payload["offline/registry.json"] = file_hash(target / "offline/registry.json")
    for name, checksum in registry["files"].items():
        if file_hash(root / name) != checksum:
            raise RuntimeError("Registry artifact changed while packaging: " + name)
        copy(name)
    study = Path("artifacts/studies/mingjian-2026-v1")
    for path in (root / study).glob("*.json"):
        copy(path)
    if (root / study / "recovery-attention-runtime").exists():
        tree(study / "recovery-attention-runtime")
    development = json.loads((root / study / "development-state.json").read_text(encoding="utf-8"))
    for value in development["pilots"].values():
        tree(Path(value["path"]))
    tree(Path("artifacts/evidence-figures/mingjian-2026-v1"))
    for provenance in (root / "artifacts/evidence-figures/mingjian-2026-v1").glob("*.provenance.json"):
        for name in json.loads(provenance.read_text(encoding="utf-8"))["source_files"]:
            copy(name)
    reports = [
        "backend-current-junit.xml",
        "backend-clean-junit.xml",
        "coverage.json",
        "clean-install-windows.json",
        "portability-reference.json",
        "model-portability-clean-windows.json",
        "model-portability-linux.json",
        "container-verification.json",
        "postgres-linux.json",
        "postgres-linux-junit.xml",
        "celery-linux.json",
        "container-broker-fault.json",
        "api-performance.json",
        "backup-restore.json",
        "runtime-consistency.json",
        "engineering-verification.json",
        "source-manifest.json",
        "attention-additivity-diagnostic.json",
        "attention-additivity-compatible.json",
        "attention-additivity-avx2-strict.json",
        "attention-additivity-default-without-mkldnn.json",
        "attention-recovery-junit.xml",
        "inference-device-feasibility.json",
    ]
    for name in reports:
        path = Path(".runtime/verification") / name
        if (root / path).is_file():
            copy(path)
    for folder in (Path(".runtime/verification"), Path(".runtime/verification/container-browser")):
        for pattern in (
            "playwright-results.json",
            "browser-provenance.json",
            "0*-accessibility.json",
            "*.png",
        ):
            for path in (root / folder).glob(pattern):
                copy(path)
    platforms = ["windows", "linux"] if args.platform == "both" else [args.platform]
    for platform in platforms:
        packages = list((root / ".cache" / ("wheels-" + platform)).glob("*.whl"))
        if not packages:
            raise RuntimeError("Offline wheelhouse missing: " + platform)
        for package in packages:
            copy(package, "offline/wheels-" + platform + "/" + package.name)
    licenses = []
    for platform in platforms:
        for package in sorted((target / "offline" / ("wheels-" + platform)).glob("*.whl")):
            with zipfile.ZipFile(package) as archive:
                metadata_path = next(n for n in archive.namelist() if n.endswith(".dist-info/METADATA"))
                metadata = Parser().parsestr(archive.read(metadata_path).decode("utf-8"))
                licenses.append(
                    {
                        "platform": platform,
                        "name": metadata["Name"],
                        "version": metadata["Version"],
                        "license_expression": metadata.get("License-Expression"),
                        "license_metadata": metadata.get("License"),
                        "license_files_in_wheel": [
                            n
                            for n in archive.namelist()
                            if ".dist-info/" in n
                            and any(v in n.lower() for v in ("license", "copying", "notice"))
                        ],
                        "wheel_sha256": file_hash(package),
                    }
                )
    atomic_json(target / "offline/third-party-packages.json", licenses)
    payload["offline/third-party-packages.json"] = file_hash(target / "offline/third-party-packages.json")
    if source_fingerprint() != source:
        raise RuntimeError("Backend source changed during packaging")
    manifest = {
        "schema": 1,
        "at": now(),
        "source_hash": source,
        "payload_files": payload,
        "status": "incomplete_preview" if args.preview else "engineering_verified",
        "platforms": platforms,
        "model_packages": len(registry["tables"]["models"]),
        "credentials_included": False,
        "user_database_included": False,
        "container_images_included": False,
        "runtime_prerequisite": "Python 3.12 for the selected platform",
        "report_and_slides": "deferred_pending_user_engineering_review",
    }
    atomic_json(target / "release-manifest.json", manifest)
    (target / "release-manifest.sha256").write_text(
        file_hash(target / "release-manifest.json") + "\n", encoding="ascii"
    )
    from verify_release import verify

    verify(target)
    record = {
        "at": now(),
        "source_hash": source,
        "directory": target.relative_to(root).as_posix(),
        "status": manifest["status"],
        "manifest_sha256": file_hash(target / "release-manifest.json"),
        "files": len(payload),
        "payload_bytes": sum((target / p).stat().st_size for p in payload),
    }
    if args.archive:
        archive_path = root / "deliverables" / ("mingjian-" + source[:16] + "-" + identity + ".zip")
        archive_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
            for path in sorted(target.rglob("*")):
                if path.is_file():
                    archive.write(path, "mingjian/" + path.relative_to(target).as_posix())
        record.update(
            archive=archive_path.relative_to(root).as_posix(), archive_sha256=file_hash(archive_path)
        )
    atomic_json(root / ".runtime/verification/release-build.json", record)
    print("Offline payload prepared:", record["directory"], "; status:", record["status"], flush=True)


if __name__ == "__main__":
    main()
