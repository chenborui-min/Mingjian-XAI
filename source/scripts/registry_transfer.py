"""Transfer verified data/models/policies without accounts, sessions or user cases."""

import argparse
import json
from pathlib import Path

from mingjian.common import atomic_json, digest, file_hash, now
from mingjian.config import settings
from mingjian.db import ActiveRelease, AuditEvent, Base, Case, Model, Release, init_db, transaction
from mingjian.experiments import source_fingerprint
from mingjian.models import publish_model
from sqlalchemy import func, select

TABLES = {"datasets", "models", "experiments", "policies", "active_policies"}


def export_registry(path):
    root = settings().root
    tables = {}
    with transaction() as session:
        for table in Base.metadata.sorted_tables:
            if table.name in TABLES:
                statement = select(table)
                if table.name == "experiments":
                    statement = statement.where(table.c.status == "completed")
                tables[table.name] = [dict(row) for row in session.execute(statement).mappings()]
        releases = [
            {"dataset_id": active.dataset_id, "model_id": session.get(Release, active.release_id).model_id}
            for active in session.scalars(select(ActiveRelease))
        ]
    allowed_experiments = {e["id"] for e in tables["experiments"]}
    tables["policies"] = [p for p in tables["policies"] if p["experiment_id"] in allowed_experiments]
    allowed_policies = {p["id"] for p in tables["policies"]}
    tables["active_policies"] = [p for p in tables["active_policies"] if p["policy_id"] in allowed_policies]
    files = {}

    def include(path):
        path = (root / path).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise RuntimeError("Registry artifact missing or outside project")
        files[path.relative_to(root).as_posix()] = file_hash(path)

    for row in tables["datasets"]:
        include(row["path"])
        include(Path(row["path"]).with_suffix(".manifest.json"))
        raw_csv = Path("data/raw/uploads") / (row["profile"].get("source_sha256", "") + ".csv")
        if (root / raw_csv).is_file():
            include(raw_csv)
    for row in tables["models"]:
        include(row["path"])
        include(Path(row["path"]).with_name("manifest.json"))
    for row in tables["policies"]:
        directory = root / Path(row["path"]).parent
        for file in directory.rglob("*"):
            if file.is_file():
                include(file.relative_to(root))
    for row in tables["experiments"]:
        directory = (root / row["path"]).resolve()
        if not directory.is_relative_to(root / "artifacts") or not directory.is_dir():
            raise RuntimeError("Exported experiment artifact directory is unavailable")
        for file in directory.rglob("*"):
            if file.is_file():
                include(file.relative_to(root))
    for raw in (root / "data/raw").glob("*.zip"):
        include(raw.relative_to(root))
    envelope = {
        "schema": 1,
        "at": now(),
        "source_hash": source_fingerprint(),
        "tables": tables,
        "files": files,
        "active_models": releases,
        "excluded": [
            "users",
            "login_sessions",
            "cases",
            "predictions",
            "reviews",
            "jobs",
            "outbox",
            "credentials",
            "mlflow database",
        ],
    }
    atomic_json(path, envelope)
    print("Registry export:", len(tables["models"]), "models;", len(files), "verified files", flush=True)


def import_registry(path, publish=False):
    root = settings().root
    envelope = json.loads(path.read_text(encoding="utf-8"))
    if envelope["schema"] != 1:
        raise RuntimeError("Unsupported registry export schema")
    for name, checksum in envelope["files"].items():
        file = (root / name).resolve()
        if not file.is_relative_to(root) or not file.is_file() or file_hash(file) != checksum:
            raise RuntimeError("Registry file integrity failure: " + name)
    init_db()
    signature = digest(envelope)
    with transaction() as session:
        existing = session.scalar(select(func.count()).select_from(Model))
        if existing:
            previous = session.scalars(select(AuditEvent).where(AuditEvent.kind == "registry.imported")).all()
            if any(p.data.get("export_digest") == signature for p in previous):
                print("Retained identical verified registry import", flush=True)
                return
            raise RuntimeError("Destination already has models; refusing to mix registries")
        if session.scalar(select(func.count()).select_from(Case)):
            raise RuntimeError("Destination has user cases; use a fresh registry")
        for table in Base.metadata.sorted_tables:
            if table.name in TABLES:
                rows = envelope["tables"].get(table.name, [])
                if table.name == "models":
                    rows = [{**r, "state": "validated"} for r in rows]
                if rows:
                    session.execute(table.insert(), rows)
        session.add(
            AuditEvent(
                kind="registry.imported",
                data={
                    "export_digest": signature,
                    "models": len(envelope["tables"]["models"]),
                    "source_hash": envelope["source_hash"],
                    "credential_transfer": False,
                },
            )
        )
    if publish:
        for active in envelope["active_models"]:
            publish_model(active["model_id"], None)
    print("Imported verified registry; local accounts retained", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["export", "import"])
    parser.add_argument("path", type=Path)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args()
    if args.action == "export":
        export_registry(args.path)
    else:
        import_registry(args.path, args.publish)


if __name__ == "__main__":
    main()
