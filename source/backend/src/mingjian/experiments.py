import io
import json
import os
import time
from importlib.metadata import version
from uuid import NAMESPACE_URL, uuid5

import joblib
import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegressionCV
from sklearn.model_selection import StratifiedKFold, TimeSeriesSplit
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sqlalchemy import select

from mingjian.checkpoints import checkpoint_case, single_study_writer
from mingjian.common import DomainError, atomic_bytes, atomic_json, digest, file_hash, now, plain
from mingjian.config import settings
from mingjian.data import get_dataset, load_frame
from mingjian.db import AuditEvent, Dataset, Experiment, Model, Policy, transaction, uid
from mingjian.explain import diagnostic_vector, explain, native_explanation, probability_shap
from mingjian.models import get_model, load_bundle


def source_fingerprint():
    return digest(
        {
            path.name: file_hash(path)
            for path in sorted((settings().root / "backend/src/mingjian").glob("*.py"))
        }
    )


def unseal_protocol(model, dataset, study_id=None):
    """Freeze all registered candidate IDs and source before accessing test labels."""
    if not study_id:
        raise DomainError("study_not_frozen", "正式测试需要已冻结的完整研究编号", 409)
    from mingjian.study import load_frozen_study

    study = load_frozen_study(study_id)
    registered = {row["id"]: row for row in study["models"].values()}
    if model.id not in registered or registered[model.id]["checksum"] != model.checksum:
        raise DomainError("study_model_mismatch", "模型不属于冻结研究矩阵", 409)
    if study["datasets"][dataset.task]["checksum"] != dataset.checksum:
        raise DomainError("study_dataset_mismatch", "数据指纹与冻结研究不一致", 409)
    with transaction() as session:
        current = session.get(Dataset, dataset.id)
        frozen = current.profile.get("frozen_protocol")
        code_hash = source_fingerprint()
        if frozen:
            if (
                model.id not in frozen["model_ids"]
                or frozen["source_hash"] != code_hash
                or frozen.get("study_id") != study_id
            ):
                raise DomainError(
                    "protocol_changed",
                    "最终测试已开放；模型或代码超出原冻结协议，请登记新的确认性评估设计",
                    409,
                )
            return frozen
        ids = [row["id"] for row in study["models"].values() if row["dataset_id"] == dataset.id]
        protocol = {
            "schema": 2,
            "study_id": study_id,
            "source_hash": code_hash,
            "dataset_checksum": dataset.checksum,
            "model_ids": sorted(ids),
            "frozen_at": now(),
            "primary_metric": "average_precision",
            "review_fractions": [0.1, 0.2, 0.3],
            "note": "source and registered models frozen before first final test access",
        }
        current.profile = {**current.profile, "test_unsealed": True, "frozen_protocol": protocol}
        session.add(
            AuditEvent(kind="protocol.test_unsealed", data={"dataset_id": dataset.id, "protocol": protocol})
        )
        atomic_json(settings().root / f"artifacts/protocols/{dataset.id}.json", protocol)
        return protocol


def selection_metrics(errors, priorities, fraction):
    n = len(errors)
    if not n:
        return {
            "review_fraction": 0,
            "review_count": 0,
            "error_capture": None,
            "review_error_rate": None,
            "retained_error_rate": None,
            "retained_count": 0,
        }
    count = min(n, max(1, int(round(n * fraction))))
    chosen = np.argsort(-priorities, kind="stable")[:count]
    retained = np.ones(n, dtype=bool)
    retained[chosen] = False
    return {
        "review_fraction": count / n,
        "review_count": count,
        "error_capture": float(errors[chosen].sum() / errors.sum()) if errors.sum() else None,
        "review_error_rate": float(errors[chosen].mean()),
        "retained_error_rate": float(errors[retained].mean()) if retained.any() else None,
        "retained_count": int(retained.sum()),
    }


def paired_capture_interval(errors, a, b, seed, repeats=300, block_size=1):
    rng = np.random.default_rng(seed)
    differences = []
    for _ in range(repeats):
        if block_size > 1:
            starts = rng.integers(0, len(errors), int(np.ceil(len(errors) / block_size)))
            indices = np.concatenate([(s + np.arange(block_size)) % len(errors) for s in starts])[
                : len(errors)
            ]
        else:
            indices = rng.integers(0, len(errors), len(errors))
        if not errors[indices].sum():
            continue
        left = selection_metrics(errors[indices], a[indices], 0.2)["error_capture"]
        right = selection_metrics(errors[indices], b[indices], 0.2)["error_capture"]
        differences.append(left - right)
    return {
        "difference_b5_minus_b3_at_q20": float(
            selection_metrics(errors, a, 0.2)["error_capture"]
            - selection_metrics(errors, b, 0.2)["error_capture"]
        )
        if errors.sum()
        else None,
        "bootstrap_percentile_95": np.quantile(differences, [0.025, 0.975]).tolist() if differences else None,
        "bootstrap_repeats": len(differences),
        "resampling_unit": f"contiguous row blocks of {block_size}" if block_size > 1 else "case",
        "seed": seed,
    }


def frame_values(frame, dataset):
    keys = [f["key"] for f in dataset.profile["fields"]]
    return [plain(row) for row in frame[keys].to_dict("records")]


def case_noise(row_ids, seed):
    """Independent nuisance baseline, stable across batching and split sizes."""
    return np.array([np.random.default_rng([int(seed), int(row)]).normal(size=3) for row in row_ids])


def run_review(bundle, frame, dataset, evaluation, path, profile, limit, seed, progress):
    train = frame[frame.split == "D_rank"]
    if profile == "development":
        train = train.iloc[: max(40, min(len(train), limit * 5))]
        evaluation = evaluation.iloc[:limit]
    started = time.perf_counter()
    with transaction() as session:
        reference_model = session.scalar(
            select(Model)
            .where(
                Model.dataset_id == dataset.id,
                Model.family == ("logistic" if bundle.family != "logistic" else "tree"),
            )
            .order_by(Model.created_at)
            .limit(1)
        )
    reference_bundle = load_bundle(reference_model) if reference_model else None
    feature_rows, failures = [], []
    combined = pd.concat([train, evaluation])
    diagnostic_signature = digest(
        {
            "model_id": bundle.model_id,
            "reference_checksum": reference_model.checksum if reference_model else None,
            "seed": seed,
            "background": digest(bundle.reference.to_dict("records")),
            "implementation": {
                name: file_hash(settings().root / "backend/src/mingjian" / name)
                for name in ("models.py", "deep.py", "explain.py", "common.py")
                if (settings().root / "backend/src/mingjian" / name).is_file()
            },
            "versions": {p: version(p) for p in ("numpy", "scipy", "scikit-learn", "shap", "lime", "torch")},
            "features": bundle.features,
            "thread_environment": {
                key: os.environ.get(key)
                for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS")
            },
        }
    )
    for i, values in enumerate(frame_values(combined, dataset)):
        if progress:
            progress(i, len(combined), "生成真实解释诊断与排序特征")
        try:
            cache_id = digest({"diagnostic": diagnostic_signature, "input": values})
            feature_rows.append(
                checkpoint_case(
                    settings().root / f".cache/review-diagnostics/{diagnostic_signature}/{cache_id}.json",
                    cache_id,
                    lambda values=values: diagnostic_vector(
                        bundle, values, seed, reference_bundle=reference_bundle
                    ),
                )
            )
            failures.append(None)
        except Exception as error:
            if isinstance(error, DomainError) and error.code == "checkpoint_integrity":
                raise
            basic = diagnostic_vector(bundle, values, seed, extended=False, reference_bundle=reference_bundle)
            feature_rows.append(basic + [np.nan] * 3)
            failures.append(type(error).__name__)
    vectors = np.asarray(feature_rows, dtype=float)
    y = combined.target.to_numpy()
    p = bundle.probability(combined[bundle.features])
    errors = (p >= bundle.threshold) != y
    n_train = len(train)
    x, vx = vectors[:n_train], vectors[n_train:]
    e, ve = errors[:n_train].astype(int), errors[n_train:].astype(int)
    if len(np.unique(e)) < 2 or min(np.bincount(e)) < 3:
        raise DomainError(
            "insufficient_error_variation", "开发样本错误标签变化不足，请增加案例数量；不生成虚构排序器"
        )
    folds = min(4, int(min(np.bincount(e))))
    cv = (
        TimeSeriesSplit(n_splits=3)
        if dataset.task == "bank"
        else StratifiedKFold(folds, shuffle=True, random_state=seed)
    )

    def fit_sorter(a, b):
        estimator = make_pipeline(
            SimpleImputer(strategy="median", add_indicator=True, keep_empty_features=True),
            StandardScaler(),
            LogisticRegressionCV(
                Cs=[0.01, 0.1, 1], cv=cv, max_iter=1000, scoring="neg_log_loss", random_state=seed
            ),
        )
        return estimator.fit(a, b)

    rng = np.random.default_rng(seed)
    noise_train, noise_eval = case_noise(train.row_id, seed), case_noise(evaluation.row_id, seed)
    noise_train[~np.isfinite(x[:, 6:])] = np.nan
    noise_eval[~np.isfinite(vx[:, 6:])] = np.nan
    basic = fit_sorter(x[:, :6], e)
    noise = fit_sorter(np.column_stack([x[:, :6], noise_train]), e)
    full = fit_sorter(x, e)
    priorities = {
        "B0_random": rng.random(len(vx)),
        "B1_entropy": vx[:, 1],
        "B2_threshold_distance": -vx[:, 2],
        "B3_no_explanation": basic.predict_proba(vx[:, :6])[:, 1],
        "B4_random_features": noise.predict_proba(np.column_stack([vx[:, :6], noise_eval]))[:, 1],
        "B5_explanation_enhanced": full.predict_proba(vx)[:, 1],
    }
    sorters = {
        "B3_no_explanation": {"estimator": basic, "indices": list(range(6))},
        "B4_random_features": {"estimator": noise, "indices": list(range(6)), "append_noise": True},
        "B5_explanation_enhanced": {"estimator": full, "indices": list(range(9))},
    }
    # Ablate each explanation feature while keeping the sorting family and protocol fixed.
    for column, name in ((6, "local_fidelity"), (7, "repeat_stability"), (8, "contribution_variation")):
        indices = [i for i in range(9) if i != column]
        fitted = fit_sorter(x[:, indices], e)
        priorities["ablate_" + name] = fitted.predict_proba(vx[:, indices])[:, 1]
        sorters["ablate_" + name] = {"estimator": fitted, "indices": indices}
    failed_evaluation = np.array([failure is not None for failure in failures[n_train:]])
    results = []
    for name, scores in priorities.items():
        if name == "B5_explanation_enhanced":
            scores = scores.copy()
            scores[failed_evaluation] = (
                2.0  # explicit mandatory review priority, never a fabricated probability
            )
            priorities[name] = scores
        for fraction in [0.1, 0.2, 0.3, 0.4, 0.5]:
            results.append({"method": name, **selection_metrics(ve, scores, fraction)})
    predictions = pd.DataFrame(
        {
            "row_id": evaluation.row_id.to_numpy(),
            "error": ve,
            "probability": p[n_train:],
            **priorities,
            "explanation_failed": failed_evaluation,
        }
    )
    predictions.to_parquet(path / "review_ranking_results.parquet", index=False)
    pd.DataFrame(
        vectors,
        columns=[
            "probability",
            "entropy",
            "threshold_distance",
            "support_distance",
            "reference_disagreement",
            "reference_available",
            "lime_mae",
            "top5_jaccard",
            "shap_variation",
        ],
    ).assign(
        row_id=combined.row_id.to_numpy(),
        partition=["D_rank"] * n_train + [str(evaluation.split.iloc[0])] * len(evaluation),
        failure=failures,
    ).to_parquet(path / "explanation_diagnostics.parquet", index=False)
    buffer = io.BytesIO()
    joblib.dump(
        {
            "model_id": bundle.model_id,
            "threshold": bundle.threshold,
            "seed": seed,
            "feature_version": 2,
            "sorter": full,
            "sorters": sorters,
            "n_train": n_train,
            "training_error_count": int(e.sum()),
            "noise_rule": "independent per row_id via SeedSequence(seed,row_id)",
            "quality_gate": {
                "lime_mae_max": float(np.nanquantile(vx[:, 6], 0.95)),
                "top5_jaccard_min": float(np.nanquantile(vx[:, 7], 0.05)),
                "shap_variation_max": float(np.nanquantile(vx[:, 8], 0.95)),
                "fit_split": "D_gate",
                "meaning": "development quantile anomaly limits for diagnostic_vector v2, not error probabilities",
            }
            if str(evaluation.split.iloc[0]) == "D_gate"
            else None,
            "feature_count": 9,
            "capacity_audit": {
                name: int(spec["estimator"][-1].coef_.shape[1]) for name, spec in sorters.items()
            },
            "reference_model_id": reference_model.id if reference_model else None,
            "reference_model_checksum": reference_model.checksum if reference_model else None,
            "review_cutoff": float(np.quantile(priorities["B5_explanation_enhanced"], 0.8))
            if str(evaluation.split.iloc[0]) == "D_gate"
            else None,
        },
        buffer,
        compress=3,
    )
    atomic_bytes(path / "review_sorter.joblib", buffer.getvalue())
    return {
        "n_train": n_train,
        "n_evaluation": len(evaluation),
        "training_error_count": int(e.sum()),
        "evaluation_error_count": int(ve.sum()),
        "diagnostic_failures": int(failed_evaluation.sum()),
        "operating_points": results,
        "paired_comparison": paired_capture_interval(
            ve,
            priorities["B5_explanation_enhanced"],
            priorities["B3_no_explanation"],
            seed,
            repeats=1000 if profile == "research" else 200,
            block_size=32 if dataset.task == "bank" else 1,
        ),
        "sorter_artifact": "review_sorter.joblib",
        "sorter_sha256": file_hash(path / "review_sorter.joblib"),
        "full_development_validation": len(train) == int((frame.split == "D_rank").sum())
        and len(evaluation) == int((frame.split == "D_gate").sum())
        and str(evaluation.split.iloc[0]) == "D_gate",
        "feature_definition": "actual calibrated-pipeline explanations; fixed diagnostic budget v2",
        "seconds": time.perf_counter() - started,
    }


@single_study_writer
def run_suite(
    model_id,
    suite="explanation",
    profile="development",
    limit=12,
    seed=17,
    confirm_protocol=False,
    progress=None,
    study_id=None,
    budget_regime="equal_calls",
):
    allowed = {"explanation", "counterfactual", "review", "attention", "final_evaluation"}
    if suite not in allowed or profile not in {"development", "research"}:
        raise DomainError("invalid_experiment", "实验配置不合法")
    if budget_regime not in {"equal_calls", "equal_time"}:
        raise DomainError("invalid_budget_regime", "预算对照条件不合法", 422)
    model = get_model(model_id)
    bundle = load_bundle(model)
    dataset = get_dataset(model.dataset_id)
    if suite == "final_evaluation" or profile == "research":
        if not confirm_protocol:
            raise DomainError("protocol_not_frozen", "使用封存测试数据必须确认协议已冻结", 409)
        protocol = unseal_protocol(model, dataset, study_id)
        split = "D_test"
    else:
        protocol, split = None, "D_gate"
    frame = load_frame(dataset)
    evaluation = frame[frame.split == split]
    eligible_denominator = len(evaluation)
    if suite == "counterfactual":
        probability = bundle.probability(evaluation[bundle.features])
        evaluation = evaluation.loc[probability >= bundle.threshold]
    eligible_count = len(evaluation)
    if suite == "review" and profile == "development":
        evaluation = evaluation.iloc[:limit]
    if suite not in {"review", "final_evaluation"}:
        if profile == "research":
            from mingjian.study import load_frozen_study

            frozen_config = load_frozen_study(study_id)["config"]
            target_n = frozen_config[suite]["n_cases"]
        else:
            target_n = limit
        evaluation = evaluation.sample(min(target_n, len(evaluation)), random_state=seed)
    run_id = (
        str(uuid5(NAMESPACE_URL, f"mingjian/{study_id}/{model_id}/{suite}/{seed}/{budget_regime}"))
        if profile == "research"
        else uid()
    )
    path = settings().root / f"artifacts/experiments/{run_id}"
    path.mkdir(parents=True, exist_ok=profile == "research")
    with transaction() as session:
        previous = session.get(Experiment, run_id)
    if previous and previous.status == "completed":
        manifest = json.loads((path / "artifact_manifest.json").read_text(encoding="utf-8"))
        if any(file_hash(path / name) != checksum for name, checksum in manifest["files"].items()):
            raise DomainError("experiment_integrity", "已完成实验的产物指纹不一致", 409)
        return {"experiment_id": run_id, "path": previous.path, "summary": previous.summary}
    config = {
        "id": run_id,
        "dataset_id": dataset.id,
        "model_id": model_id,
        "suite": suite,
        "profile": profile,
        "seed": seed,
        "split": split,
        "requested_limit": None if profile == "research" else limit,
        "protocol": protocol,
        "source_hash": source_fingerprint(),
        "started_at": now(),
        "n": len(evaluation),
        "budget_regime": budget_regime,
        "eligibility_denominator": eligible_denominator,
        "eligible_count": eligible_count,
    }
    protocol_path = path / "protocol.json"
    if protocol_path.exists():
        previous_config = json.loads(protocol_path.read_text(encoding="utf-8"))
        if any(previous_config[k] != v for k, v in config.items() if k != "started_at"):
            raise DomainError("experiment_config_changed", "已有实验断点与本次配置不同", 409)
        config = previous_config
    else:
        atomic_json(protocol_path, config)
    checkpoint_identity = digest(config)
    with transaction() as session:
        record = session.get(Experiment, run_id)
        if record:
            record.status = "running"
        else:
            session.add(
                Experiment(
                    id=run_id,
                    dataset_id=dataset.id,
                    kind=suite,
                    status="running",
                    path=path.relative_to(settings().root).as_posix(),
                    summary=config,
                )
            )
    started = time.perf_counter()
    try:
        if suite == "final_evaluation":
            from mingjian.evaluation import prediction_evaluation

            result = prediction_evaluation(bundle, evaluation, dataset, path, seed)
        elif suite == "review":
            if profile == "research":
                from mingjian.frozen_review import evaluate_frozen_review
                from mingjian.study import load_frozen_study

                study = load_frozen_study(study_id)
                key = f"{dataset.task}/{bundle.family}/{bundle.seed}"
                if key not in study["policies"]:
                    raise DomainError("frozen_policy_required", "此模型未登记确认性复核策略", 409)
                result = evaluate_frozen_review(
                    study["policies"][key]["id"], bundle, dataset, evaluation, path, seed, progress
                )
            else:
                result = run_review(bundle, frame, dataset, evaluation, path, profile, limit, seed, progress)
        elif suite == "explanation":
            rows, failures, all_results = [], [], []
            for i, (row_id, values) in enumerate(
                zip(evaluation.row_id, frame_values(evaluation, dataset), strict=True)
            ):
                if progress:
                    progress(i, len(evaluation), "解释审计 · 忠实度、重复稳定性和全局贡献")
                try:
                    evidence = checkpoint_case(
                        path / f"cases/{row_id}.json",
                        checkpoint_identity,
                        lambda values=values: explain(
                            bundle, values, "deep" if profile == "research" else "standard", seed
                        ),
                    )
                    rows.append(
                        {
                            "row_id": int(row_id),
                            "lime_mae": evidence["diagnostics"]["lime_independent_mae_mean"],
                            "min_jaccard": min(evidence["diagnostics"]["shap_top_k_jaccard"]),
                            "additivity_residual": evidence["probability_shap"]["additivity_residual"],
                            "seconds": evidence["seconds"],
                        }
                    )
                    all_results.append(evidence)
                except Exception as error:
                    if isinstance(error, DomainError) and error.code == "checkpoint_integrity":
                        raise
                    failures.append({"row_id": int(row_id), "error": type(error).__name__})
            pd.DataFrame(rows).to_parquet(path / "explanation_audit.parquet", index=False)
            contributions = np.array(
                [[v["contribution"] for v in e["probability_shap"]["contributions"]] for e in all_results]
            )
            result = {
                "attempted": len(evaluation),
                "succeeded": len(rows),
                "failures": failures,
                "mean_lime_mae": float(np.mean([r["lime_mae"] for r in rows])) if rows else None,
                "mean_top5_jaccard": float(np.mean([r["min_jaccard"] for r in rows])) if rows else None,
                "mean_absolute_shap": [
                    {"key": key, "value": float(np.abs(contributions[:, i]).mean())}
                    for i, key in enumerate(bundle.features)
                ]
                if len(contributions)
                else [],
                "diagnostic_rows": rows,
            }
            if not rows:
                raise DomainError("audit_failed", "解释审计未成功，失败明细已保留", 409, failures)
        elif suite == "attention":
            if bundle.family != "tabnet":
                raise DomainError("attention_unsupported", "此诊断需要选择真实TabNet模型", 422)
            rows = []
            for i, values in enumerate(frame_values(evaluation, dataset)):
                if progress:
                    progress(i, len(evaluation), "TabNet注意力与独立扰动对照")
                case_file = path / f"cases/attention-{evaluation.iloc[i].row_id}.json"
                if case_file.exists() and case_file.with_suffix(".json.checkpoint.json").exists():
                    cached = checkpoint_case(case_file, checkpoint_identity, lambda: None)
                    rows.extend(cached)
                    continue
                first_row = len(rows)
                native = native_explanation(bundle, values)
                weights = np.asarray([s["weights"] for s in native["steps"]]).mean(axis=0)
                shap = probability_shap(bundle, values, seed, permutations=4)
                shap_values = np.array([v["contribution"] for v in shap["contributions"]])
                rng = np.random.default_rng(seed + i)
                orders = {
                    "attention": np.argsort(-weights),
                    "shap": np.argsort(-abs(shap_values)),
                    "random": rng.permutation(len(bundle.features)),
                }
                original = float(bundle.probability(bundle.as_frame(values))[0])
                donors = bundle.reference.sample(min(5, len(bundle.reference)), random_state=seed + i)
                for method, order in orders.items():
                    for k in (1, 3, 5, min(10, len(bundle.features))):
                        modified = pd.DataFrame([values] * len(donors))
                        for j in order[:k]:
                            key = bundle.features[j]
                            modified[key] = donors[key].to_numpy()
                        change = float(
                            np.abs(bundle.probability(modified[bundle.features]) - original).mean()
                        )
                        rows.append(
                            {
                                "row_id": int(evaluation.iloc[i].row_id),
                                "method": method,
                                "replaced_fields": k,
                                "mean_absolute_probability_change": change,
                            }
                        )
                if i == 0:
                    atomic_json(path / "attention_masks.json", native)
                checkpoint_case(case_file, checkpoint_identity, lambda first_row=first_row: rows[first_row:])
            pd.DataFrame(rows).to_parquet(path / "attention_perturbations.parquet", index=False)
            result = {
                "rows": rows,
                "note": "observed-reference feature replacement; diagnostic, not causal proof",
            }
        else:
            from mingjian.counterfactual import search
            from mingjian.version_audit import audit_manifest, freeze_audit_versions

            allowed_ids = None
            if profile == "research":
                from mingjian.study import load_frozen_study

                frozen_study = load_frozen_study(study_id)
                allowed_ids = [m["id"] for m in frozen_study["models"].values()]
                cf_config = frozen_study["config"]["counterfactual"]
                limit_config = cf_config[budget_regime]
                call_budget = limit_config.get("budget", limit_config.get("calls_safety_cap"))
                time_budget = limit_config.get("seconds", limit_config.get("seconds_safety_cap"))
            else:
                cf_config, call_budget, time_budget = {"count": 3, "margin": 0.03, "max_changes": 3}, 1500, 5
            versions = freeze_audit_versions(model, allowed_ids)

            variants = [
                ("C0_nearest", "nearest", False, False),
                ("C1_dice_random", "dice_random", False, False),
                ("C2_dice_genetic", "dice_genetic", False, False),
                ("C3_beam", "beam", False, False),
                ("C4_support", "beam", False, True),
                ("C5_full", "beam", True, True),
            ]
            rows, audit_rows, candidate_rows = [], [], []
            for i, values in enumerate(frame_values(evaluation, dataset)):
                order_rng = np.random.default_rng(
                    [seed, int(evaluation.iloc[i].row_id), 0 if budget_regime == "equal_calls" else 1]
                )
                order = order_rng.permutation(len(variants))
                for method_order_index, variant_index in enumerate(order):
                    name, method, robust, support = variants[variant_index]
                    if progress:
                        progress(
                            i * len(variants) + method_order_index,
                            len(evaluation) * len(variants),
                            name,
                        )
                    attempt_started = time.perf_counter()
                    try:

                        def compute_case(values=values, method=method, robust=robust, support=support):
                            return search(
                                bundle,
                                values,
                                method=method,
                                robust=robust,
                                support=support,
                                seed=seed,
                                count=cf_config["count"],
                                margin=cf_config["margin"],
                                max_changes=cf_config["max_changes"],
                                budget=call_budget,
                                seconds=time_budget,
                                audit_models=versions,
                            )

                        output = checkpoint_case(
                            path / f"cases/{evaluation.iloc[i].row_id}-{name}.json",
                            checkpoint_identity,
                            compute_case,
                        )
                        best = output["candidates"][0] if output["candidates"] else None
                        rows.append(
                            {
                                "row_id": int(evaluation.iloc[i].row_id),
                                "method": name,
                                "execution_order": method_order_index,
                                "status": output["status"],
                                "success": best is not None,
                                "distance": best["distance"] if best else None,
                                "independent_stress_validity": best["input_stress_validity"]
                                if best
                                else None,
                                "calls": output["generation_calls"],
                                "audit_calls": output["audit_calls"],
                                "seconds": output["seconds"],
                                "generation_seconds": output.get("generation_seconds"),
                                "independent_audit_seconds": output.get("independent_audit_seconds"),
                                "model_update_validity": best["model_update_validity"] if best else None,
                                "stability_weighted_coverage": best["input_stress_validity"] if best else 0.0,
                                "version_weighted_coverage": best["model_update_validity"] if best else 0.0,
                                "candidate_count": len(output["candidates"]),
                            }
                        )
                        for rank, candidate in enumerate(output["candidates"]):
                            common = {
                                "row_id": int(evaluation.iloc[i].row_id),
                                "method": name,
                                "candidate_rank": rank,
                                "budget_regime": budget_regime,
                            }
                            candidate_rows.append(
                                {
                                    **common,
                                    "distance": candidate["distance"],
                                    "changed": candidate["changed"],
                                    "input_stress_validity": candidate["input_stress_validity"],
                                    "model_update_validity": candidate["model_update_validity"],
                                    "hard_constraints_pass": candidate["hard_constraints_pass"],
                                }
                            )
                            audit_rows.extend(
                                {**common, "audit_type": "input", **row} for row in candidate["input_audit"]
                            )
                            audit_rows.extend(
                                {**common, "audit_type": "refit", **row} for row in candidate["model_audit"]
                            )
                    except Exception as error:
                        if isinstance(error, DomainError) and error.code == "checkpoint_integrity":
                            raise
                        rows.append(
                            {
                                "row_id": int(evaluation.iloc[i].row_id),
                                "method": name,
                                "status": "error",
                                "success": False,
                                "error": type(error).__name__,
                                "seconds": time.perf_counter() - attempt_started,
                                "stability_weighted_coverage": 0.0,
                                "version_weighted_coverage": 0.0,
                            }
                        )
            pd.DataFrame(rows).to_parquet(path / "counterfactual_attempts.parquet", index=False)
            pd.DataFrame(candidate_rows).to_parquet(path / "counterfactual_candidates.parquet", index=False)
            pd.DataFrame(audit_rows).to_parquet(path / "robustness_audit.parquet", index=False)
            result = {
                "rows": rows,
                "audit_versions": audit_manifest(versions),
                "budget": {
                    "regime": budget_regime,
                    "generation_calls_cap": call_budget,
                    "generation_seconds_cap": time_budget,
                },
                "eligibility": {
                    "pool": eligible_denominator,
                    "eligible": eligible_count,
                    "sampled": len(evaluation),
                    "rule": "p >= frozen tau; target p <= tau-margin; all sampled attempts in denominator",
                },
            }
            if rows:
                from mingjian.counterfactual_stats import counterfactual_statistics

                result.update(counterfactual_statistics(rows, seed, temporal=dataset.task == "bank"))
            else:
                result.update(summaries=[], paired_comparisons=[])
        summary = plain({**config, "status": "completed", "seconds": time.perf_counter() - started, **result})
        atomic_json(path / "summary.json", summary)
        from mingjian.plots import plot_experiment

        plot_experiment(path, summary)
        manifest = {
            "id": run_id,
            "files": {
                p.relative_to(path).as_posix(): file_hash(p)
                for p in sorted(path.rglob("*"))
                if p.is_file() and p.name != "artifact_manifest.json"
            },
        }
        atomic_json(path / "artifact_manifest.json", manifest)
        with transaction() as session:
            current = session.get(Experiment, run_id)
            current.status, current.summary = "completed", summary
            session.flush()
            if suite == "review" and profile == "development":
                session.add(
                    Policy(
                        model_id=model.id,
                        experiment_id=run_id,
                        state="candidate",
                        path=(path / "review_sorter.joblib").relative_to(settings().root).as_posix(),
                        checksum=summary["sorter_sha256"],
                        manifest={
                            "model_checksum": model.checksum,
                            "threshold": bundle.threshold,
                            "full_development_validation": summary["full_development_validation"],
                            "n_train": summary["n_train"],
                            "n_evaluation": summary["n_evaluation"],
                            "split": split,
                            "feature_version": 2,
                        },
                    )
                )
        return {
            "experiment_id": run_id,
            "path": path.relative_to(settings().root).as_posix(),
            "summary": summary,
        }
    except Exception as error:
        atomic_json(
            path / f"failures/{uid()}.json",
            {"type": type(error).__name__, "message": str(error), "config": config},
        )
        with transaction() as session:
            current = session.get(Experiment, run_id)
            current.status, current.summary = "failed", {**config, "error": type(error).__name__}
        raise
