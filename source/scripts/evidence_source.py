"""Verify the source-bound cache signature using the saved job and prediction."""

from mingjian.common import digest
from mingjian.db import Job, Prediction, transaction
from mingjian.models import get_model
from mingjian.policies import active_policy
from mingjian.version_audit import audit_manifest, freeze_audit_versions


def matches_current_source(evidence, source):
    with transaction() as session:
        job = session.get(Job, evidence["job_id"])
        prediction = session.get(Prediction, evidence["prediction_id"])
    if job is None or prediction is None or job.kind not in {"explanation", "counterfactual"}:
        return False
    model = get_model(prediction.model_id)
    policy = active_policy(model.id) if job.kind == "explanation" else None
    versions = freeze_audit_versions(model) if job.kind == "counterfactual" else []
    expected = digest(
        {
            "parameters": {k: v for k, v in job.payload.items() if k not in {"prediction_id", "refresh"}},
            "kind": job.kind,
            "input_hash": prediction.snapshot["input_hash"],
            "model_checksum": model.checksum,
            "model_id": model.id,
            "background_hash": model.manifest["background_hash"],
            "target_class": 1,
            "policy_id": policy.id if policy else None,
            "source_hash": source,
            "audit_versions": audit_manifest(versions),
        }
    )
    return evidence["result"].get("provenance", {}).get("cache_key") == expected
