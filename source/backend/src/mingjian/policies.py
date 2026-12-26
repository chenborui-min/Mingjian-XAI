import joblib
import numpy as np

from mingjian.common import DomainError, file_hash
from mingjian.config import settings
from mingjian.db import ActivePolicy, AuditEvent, Policy, transaction
from mingjian.explain import diagnostic_vector
from mingjian.models import get_model, load_bundle


def publish_policy(policy_id, actor_id):
    with transaction() as session:
        policy = session.get(Policy, policy_id)
        if not policy:
            raise DomainError("policy_not_found", "复核策略不存在", 404)
        if not policy.manifest["full_development_validation"]:
            raise DomainError(
                "policy_not_validated", "仅完成小样本检查的策略不能发布，请完成全部D_rank和D_gate验证", 409
            )
        model = get_model(policy.model_id)
        if model.checksum != policy.manifest["model_checksum"]:
            raise DomainError("policy_model_mismatch", "策略与模型指纹不匹配", 409)
        bundle = load_bundle(model)
        if bundle.threshold != policy.manifest["threshold"]:
            raise DomainError("policy_threshold_mismatch", "分类阈值改变后需要重建复核策略", 409)
        path = (settings().root / policy.path).resolve()
        if not path.is_relative_to(settings().root / "artifacts") or file_hash(path) != policy.checksum:
            raise DomainError("policy_integrity", "复核策略文件校验失败", 409)
        active = session.get(ActivePolicy, model.id)
        if active:
            active.policy_id = policy.id
        else:
            session.add(ActivePolicy(model_id=model.id, policy_id=policy.id))
        policy.state = "published"
        session.add(
            AuditEvent(
                actor_id=actor_id,
                kind="policy.published",
                data={"policy_id": policy.id, "model_id": model.id},
            )
        )
        return {"policy_id": policy.id, "model_id": model.id, "state": policy.state}


def active_policy(model_id):
    with transaction() as session:
        active = session.get(ActivePolicy, model_id)
        return session.get(Policy, active.policy_id) if active else None


def review_priority(bundle, values):
    policy = active_policy(bundle.model_id)
    if not policy:
        return None
    path = (settings().root / policy.path).resolve()
    if not path.is_relative_to(settings().root / "artifacts") or file_hash(path) != policy.checksum:
        raise DomainError("policy_integrity", "复核策略文件完整性检查失败", 409)
    package = joblib.load(path)
    if package["model_id"] != bundle.model_id or package["threshold"] != bundle.threshold:
        raise DomainError("policy_incompatible", "复核策略与冻结预测不兼容", 409)
    reference = (
        load_bundle(get_model(package["reference_model_id"])) if package.get("reference_model_id") else None
    )
    if reference and get_model(package["reference_model_id"]).checksum != package["reference_model_checksum"]:
        raise DomainError("policy_reference_mismatch", "复核策略参考模型指纹不匹配", 409)
    try:
        features = np.array(diagnostic_vector(bundle, values, package["seed"], reference_bundle=reference))[
            None
        ]
    except Exception as error:
        return {
            "policy_id": policy.id,
            "score": 2.0,
            "cutoff": package["review_cutoff"],
            "review_required": True,
            "mandatory_review": True,
            "reason": "diagnostic_computation_failed",
            "diagnostic_error_type": type(error).__name__,
            "meaning": "mandatory review sentinel after diagnostic failure; not an error probability",
        }
    score = float(package["sorter"].predict_proba(features)[0, 1])
    quality_gate = package.get("quality_gate")
    flags = []
    if quality_gate:
        for index, key, direction in (
            (6, "lime_mae_max", 1),
            (7, "top5_jaccard_min", -1),
            (8, "shap_variation_max", 1),
        ):
            if features[0, index] * direction > quality_gate[key] * direction:
                flags.append(key)
    return {
        "policy_id": policy.id,
        "score": score,
        "cutoff": package["review_cutoff"],
        "review_required": score >= package["review_cutoff"],
        "meaning": "relative review priority; not a calibrated error probability",
        "quality_gate": quality_gate,
        "quality_flags": flags,
    }
