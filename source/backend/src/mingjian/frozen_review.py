"""Final review evaluation reuses all development-fitted sorters without refitting."""

import time

import joblib
import numpy as np
import pandas as pd

from mingjian.checkpoints import checkpoint_case
from mingjian.common import DomainError, digest, file_hash
from mingjian.config import settings
from mingjian.db import Policy, transaction
from mingjian.experiments import case_noise, frame_values, paired_capture_interval, selection_metrics
from mingjian.explain import diagnostic_vector
from mingjian.models import get_model, load_bundle


def evaluate_frozen_review(policy_id, bundle, dataset, evaluation, path, seed, progress=None):
    start = time.perf_counter()
    with transaction() as session:
        policy = session.get(Policy, policy_id)
    if not policy or policy.model_id != bundle.model_id or not policy.manifest["full_development_validation"]:
        raise DomainError("frozen_policy_required", "正式复核评估需要同模型的完整开发策略", 409)
    artifact = settings().root / policy.path
    if file_hash(artifact) != policy.checksum:
        raise DomainError("policy_integrity", "冻结策略校验失败", 409)
    package = joblib.load(artifact)
    if "sorters" not in package or package["threshold"] != bundle.threshold:
        raise DomainError("incomplete_frozen_policy", "冻结策略缺少完整对照排序器或分类阈值不符", 409)
    reference = None
    if package.get("reference_model_id"):
        model = get_model(package["reference_model_id"])
        if model.checksum != package["reference_model_checksum"]:
            raise DomainError("policy_reference_mismatch", "冻结参考模型校验失败", 409)
        reference = load_bundle(model)
    rows, failures = [], []
    for i, values in enumerate(frame_values(evaluation, dataset)):
        if progress:
            progress(i, len(evaluation), "冻结排序器 · 正式全量复核评估")
        try:
            identity = digest({"policy_sha256": policy.checksum, "input": values, "seed": package["seed"]})
            row = checkpoint_case(
                path / f"cases/review-{evaluation.iloc[i].row_id}.json",
                identity,
                lambda values=values: diagnostic_vector(
                    bundle, values, package["seed"], reference_bundle=reference
                ),
            )
            rows.append(row)
            failures.append(None)
        except Exception as error:
            if isinstance(error, DomainError) and error.code == "checkpoint_integrity":
                raise
            rows.append(
                diagnostic_vector(bundle, values, package["seed"], extended=False, reference_bundle=reference)
                + [np.nan] * 3
            )
            failures.append(type(error).__name__)
    vectors = np.asarray(rows, dtype=float)
    noise = case_noise(evaluation.row_id, package["seed"])
    noise[~np.isfinite(vectors[:, 6:])] = np.nan
    rng = np.random.default_rng(seed)
    priorities = {
        "B0_random": rng.random(len(evaluation)),
        "B1_entropy": vectors[:, 1],
        "B2_threshold_distance": -vectors[:, 2],
    }
    for name, spec in package["sorters"].items():
        values = vectors[:, spec["indices"]]
        if spec.get("append_noise"):
            values = np.column_stack([values, noise])
        scores = spec["estimator"].predict_proba(values)[:, 1]
        if name == "B5_explanation_enhanced":
            scores[np.array([f is not None for f in failures])] = 2
        priorities[name] = scores
    p = bundle.probability(evaluation[bundle.features])
    errors = ((p >= bundle.threshold) != evaluation.target.to_numpy()).astype(int)
    results = [
        {"method": name, **selection_metrics(errors, scores, q)}
        for name, scores in priorities.items()
        for q in (0.1, 0.2, 0.3, 0.4, 0.5)
    ]
    selected = priorities["B5_explanation_enhanced"] >= package["review_cutoff"]
    from mingjian.evaluation import group_diagnostics

    groups = group_diagnostics(
        evaluation, dataset.task, p, bundle.threshold, seed, priorities["B5_explanation_enhanced"]
    )
    pd.DataFrame(groups).to_json(path / "group_review_diagnostics.json", orient="records", force_ascii=False)
    deployed = {
        "frozen_gate_cutoff": package["review_cutoff"],
        "review_count": int(selected.sum()),
        "review_fraction": float(selected.mean()),
        "error_capture": float(errors[selected].sum() / errors.sum()) if errors.sum() else None,
        "retained_error_rate": float(errors[~selected].mean()) if (~selected).any() else None,
    }
    pd.DataFrame(
        {
            "row_id": evaluation.row_id.to_numpy(),
            "target": evaluation.target.to_numpy(),
            "error": errors,
            "probability": p,
            **priorities,
            "explanation_failed": [f is not None for f in failures],
        }
    ).to_parquet(path / "review_ranking_results.parquet", index=False)
    pd.DataFrame(vectors).assign(
        row_id=evaluation.row_id.to_numpy(), partition="D_test", failure=failures
    ).to_parquet(path / "explanation_diagnostics.parquet", index=False)
    return {
        "n_train": package["n_train"],
        "n_evaluation": len(evaluation),
        "training_error_count": package["training_error_count"],
        "evaluation_error_count": int(errors.sum()),
        "diagnostic_failures": sum(f is not None for f in failures),
        "operating_points": results,
        "frozen_cutoff_operation": deployed,
        "paired_comparison": paired_capture_interval(
            errors,
            priorities["B5_explanation_enhanced"],
            priorities["B3_no_explanation"],
            seed,
            repeats=1000,
            block_size=32 if dataset.task == "bank" else 1,
        ),
        "bank_block_sensitivity": {
            str(block): paired_capture_interval(
                errors,
                priorities["B5_explanation_enhanced"],
                priorities["B3_no_explanation"],
                seed,
                repeats=1000,
                block_size=block,
            )
            for block in (16, 64, 128)
        }
        if dataset.task == "bank"
        else None,
        "frozen_policy_id": policy.id,
        "groups": groups,
        "sorter_sha256": policy.checksum,
        "full_development_validation": False,
        "refitted_on_final": False,
        "seconds": time.perf_counter() - start,
    }
