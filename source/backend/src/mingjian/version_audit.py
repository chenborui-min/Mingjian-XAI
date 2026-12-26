"""Freeze independently refitted same-family versions before candidate generation."""

from dataclasses import dataclass

from sqlalchemy import select

from mingjian.db import Model, transaction
from mingjian.models import load_bundle


@dataclass(frozen=True)
class AuditVersion:
    model_id: str
    artifact_checksum: str
    seed: int
    threshold: float
    bundle: object

    def probability(self, records):
        return self.bundle.probability(records)

    def as_frame(self, values):
        return self.bundle.as_frame(values)


def freeze_audit_versions(model, allowed_ids=None):
    with transaction() as session:
        candidates = session.scalars(
            select(Model)
            .where(Model.dataset_id == model.dataset_id, Model.family == model.family, Model.id != model.id)
            .order_by(Model.created_at, Model.id)
        ).all()
    # Earliest immutable run for each independent seed, with the same training
    # profile. New runs cannot silently replace an already available audit seed.
    selected = {}
    for other in candidates:
        seed = other.manifest["seed"]
        if allowed_ids is not None and other.id not in allowed_ids:
            continue
        if seed == model.manifest["seed"] or other.manifest["profile"] != model.manifest["profile"]:
            continue
        if other.manifest["feature_names"] != model.manifest["feature_names"]:
            continue
        if other.manifest["dataset_checksum"] != model.manifest["dataset_checksum"]:
            continue
        selected.setdefault(seed, other)
    versions = []
    for seed, other in sorted(selected.items()):
        bundle = load_bundle(other)
        versions.append(AuditVersion(other.id, other.checksum, seed, bundle.threshold, bundle))
    return versions


def audit_manifest(versions):
    return [
        {"model_id": v.model_id, "checksum": v.artifact_checksum, "seed": v.seed, "threshold": v.threshold}
        for v in versions
    ]
