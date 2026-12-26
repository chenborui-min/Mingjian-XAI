import io
import platform
import time
from dataclasses import dataclass
from functools import lru_cache
from importlib.metadata import version
from typing import Any

import joblib
import numpy as np
import pandas as pd
from scipy.special import expit, logit
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    average_precision_score,
    balanced_accuracy_score,
    brier_score_loss,
    confusion_matrix,
    f1_score,
    log_loss,
    precision_recall_curve,
    precision_score,
    recall_score,
    roc_auc_score,
    roc_curve,
)
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.tree import DecisionTreeClassifier

from mingjian.common import DomainError, atomic_bytes, atomic_json, digest, file_hash, now, plain
from mingjian.config import settings
from mingjian.data import get_dataset, load_frame
from mingjian.db import ActiveRelease, AuditEvent, Experiment, Model, Release, transaction, uid

FAMILIES = {
    "logistic": "逻辑回归",
    "tree": "浅层决策树",
    "ebm": "EBM 加性模型",
    "xgboost": "XGBoost",
    "tabnet": "TabNet",
    "ft_transformer": "FT-Transformer · 复现变体",
}


def metrics(y, p, threshold=0.5) -> dict:
    y, p = np.asarray(y, dtype=int), np.asarray(p, dtype=float)
    predicted = (p >= threshold).astype(int)
    precision, recall, _ = precision_recall_curve(y, p)
    fpr, tpr, _ = roc_curve(y, p)
    return plain(
        {
            "n": len(y),
            "positive_rate": y.mean(),
            "average_precision": average_precision_score(y, p),
            "roc_auc": roc_auc_score(y, p) if len(np.unique(y)) == 2 else None,
            "precision": precision_score(y, predicted, zero_division=0),
            "recall": recall_score(y, predicted, zero_division=0),
            "f1": f1_score(y, predicted, zero_division=0),
            "balanced_accuracy": balanced_accuracy_score(y, predicted),
            "brier": brier_score_loss(y, p),
            "log_loss": log_loss(y, np.column_stack([1 - p, p]), labels=[0, 1]),
            "threshold": threshold,
            "confusion_matrix": confusion_matrix(y, predicted, labels=[0, 1]),
            "pr_curve": {
                "recall": recall[:: max(1, len(recall) // 120)],
                "precision": precision[:: max(1, len(precision) // 120)],
            },
            "roc_curve": {"fpr": fpr[:: max(1, len(fpr) // 120)], "tpr": tpr[:: max(1, len(tpr) // 120)]},
            "calibration": calibration_bins(y, p),
        }
    )


def calibration_bins(y, p):
    bins = []
    for left, right in zip(np.linspace(0, 1, 11)[:-1], np.linspace(0, 1, 11)[1:], strict=True):
        mask = (p >= left) & ((p < right) if right < 1 else (p <= right))
        bins.append(
            {
                "left": float(left),
                "right": float(right),
                "count": int(mask.sum()),
                "prediction": float(p[mask].mean()) if mask.any() else None,
                "observed": float(y[mask].mean()) if mask.any() else None,
            }
        )
    return bins


def make_preprocessor(fields, features):
    categories = [f["key"] for f in fields if f["in_model"] and f["type"] == "category"]
    numbers = [f for f in features if f not in categories]
    return ColumnTransformer(
        [
            ("number", StandardScaler(), numbers),
            ("category", OneHotEncoder(sparse_output=False, handle_unknown="ignore"), categories),
        ],
        remainder="drop",
        verbose_feature_names_out=False,
    )


def encoded_groups(transformer, features):
    numbers = list(transformer.transformers_[0][2])
    categories = list(transformer.transformers_[1][2])
    groups = {key: [i] for i, key in enumerate(numbers)}
    offset = len(numbers)
    if categories:
        for key, values in zip(
            categories, transformer.named_transformers_["category"].categories_, strict=True
        ):
            groups[key] = list(range(offset, offset + len(values)))
            offset += len(values)
    return {key: groups[key] for key in features}


@dataclass
class Bundle:
    model_id: str
    task: str
    features: list[str]
    fields: list[dict]
    preprocessor: Any
    estimator: Any
    calibrator: Any
    threshold: float
    reference: pd.DataFrame
    groups: dict[str, list[int]]
    family: str
    seed: int

    def encode(self, records):
        frame = records if isinstance(records, pd.DataFrame) else pd.DataFrame(records, columns=self.features)
        return self.preprocessor.transform(frame[self.features]).astype(np.float32)

    def base_probability(self, records):
        return np.clip(self.estimator.predict_proba(self.encode(records))[:, 1], 1e-7, 1 - 1e-7)

    def probability(self, records):
        raw = logit(self.base_probability(records)).reshape(-1, 1)
        return self.calibrator.predict_proba(raw)[:, 1] if self.calibrator is not None else expit(raw[:, 0])

    def as_frame(self, values):
        return pd.DataFrame([{key: values[key] for key in self.features}])


def configs(family: str, profile: str):
    candidates = {
        "logistic": [{"C": 0.1}, {"C": 1.0}, {"C": 10.0}],
        "tree": [{"max_depth": 4, "min_samples_leaf": 50}, {"max_depth": 5, "min_samples_leaf": 50}],
        "xgboost": [{"max_depth": 3, "n_estimators": 180}, {"max_depth": 5, "n_estimators": 240}],
        "ebm": [{"interactions": 0}, {"interactions": 3}],
        "tabnet": [{"n_steps": 3, "n_d": 16}, {"n_steps": 5, "n_d": 24}],
        "ft_transformer": [{"width": 32}, {"width": 48}],
    }[family]
    return candidates if profile == "research" else candidates[:1]


def fit_estimator(family, config, x, y, groups, seed, profile, eval_x=None, eval_y=None, progress=None):
    from mingjian.compute import training_device

    device = training_device(family)
    if family == "logistic":
        return LogisticRegression(max_iter=1500, random_state=seed, **config).fit(x, y)
    if family == "tree":
        return DecisionTreeClassifier(random_state=seed, **config).fit(x, y)
    if family == "xgboost":
        from xgboost import XGBClassifier

        return XGBClassifier(
            learning_rate=0.05,
            subsample=0.9,
            colsample_bytree=0.9,
            n_jobs=4,
            random_state=seed,
            eval_metric="logloss",
            device=device,
            tree_method="hist",
            **config,
        ).fit(x, y).set_params(device="cpu")
    if family == "ebm":
        from interpret.glassbox import ExplainableBoostingClassifier

        return ExplainableBoostingClassifier(
            random_state=seed,
            n_jobs=4,
            outer_bags=8,
            max_rounds=1500 if profile == "research" else 300,
            **config,
        ).fit(x, y)
    if family == "tabnet":
        import torch
        from pytorch_tabnet.callbacks import Callback
        from pytorch_tabnet.tab_model import TabNetClassifier

        torch.set_num_threads(4)
        if device == "cuda":
            torch.use_deterministic_algorithms(True)
            torch.backends.cudnn.benchmark = False

        class Heartbeat(Callback):
            def on_epoch_end(self, epoch, logs=None):
                if progress:
                    progress(epoch + 1, 100 if profile == "research" else 30)

        result = TabNetClassifier(
            n_d=config["n_d"],
            n_a=config["n_d"],
            n_steps=config["n_steps"],
            seed=seed,
            verbose=0,
            device_name=device,
        )
        options = {
            "max_epochs": config.get("epochs", 100 if profile == "research" else 30),
            "patience": 12,
            "batch_size": 1024,
            "virtual_batch_size": 128,
            "num_workers": 0,
            "drop_last": False,
            "callbacks": [Heartbeat()],
        }
        if eval_x is not None:
            options.update(eval_set=[(eval_x, eval_y)], eval_metric=["auc"])
        result.fit(x, y, **options)
        # The transient callback closes over a running job; it is not part of a
        # released predictor and must never be serialized into a model package.
        result._callback_container = None
        result.network.cpu()
        # TabNet 4.1 stores attention-group matrices as ordinary tensor
        # attributes, outside registered buffers; Module.cpu() misses them.
        for module in result.network.modules():
            for name, value in vars(module).copy().items():
                if torch.is_tensor(value):
                    setattr(module, name, value.cpu())
        result.device = torch.device("cpu")
        result.device_name = "cpu"
        result._optimizer = None
        return result
    if family == "ft_transformer":
        from mingjian.deep import FTClassifier

        result = FTClassifier(
            list(groups.values()),
            seed,
            epochs=config.get("epochs", 80 if profile == "research" else 20),
            device=device,
            **{k: v for k, v in config.items() if k != "epochs"},
        )
        return result.fit(x, y, eval_x, eval_y, callback=progress)
    raise DomainError("unknown_model", "不支持的模型类型")


def train_family(dataset_id: str, family: str, seed=17, profile="development", progress=None) -> Model:
    if family not in FAMILIES or profile not in {"development", "research"}:
        raise DomainError("invalid_training", "训练配置不合法")
    from mingjian.compute import execution_environment, training_device

    device = training_device(family)
    if device == "cuda":
        import torch

        torch.cuda.reset_peak_memory_stats()
    dataset = get_dataset(dataset_id)
    training_sources = {
        name: file_hash(settings().root / "backend/src/mingjian" / name)
        for name in ("models.py", "deep.py", "data.py", "compute.py")
        if (settings().root / "backend/src/mingjian" / name).is_file()
    }
    frame = load_frame(dataset)
    fields, features = dataset.profile["fields"], dataset.profile["features"]
    fit = frame[frame.split == "D_fit"]
    tune = frame[frame.split == "D_tune"]
    reference_transform = make_preprocessor(fields, features).fit(fit[features])
    groups = encoded_groups(reference_transform, features)
    x, vx = (
        reference_transform.transform(fit[features]).astype(np.float32),
        reference_transform.transform(tune[features]).astype(np.float32),
    )
    trials = []
    started = time.perf_counter()
    for config in configs(family, profile):
        if progress:
            progress(0, 1, f"{FAMILIES[family]} · 配置验证")
        estimator = fit_estimator(
            family,
            config,
            x,
            fit.target.to_numpy(),
            groups,
            seed,
            profile,
            vx,
            tune.target.to_numpy(),
            (lambda a, b: progress(a, b, f"{FAMILIES[family]} · 训练 {a}/{b}")) if progress else None,
        )
        p = estimator.predict_proba(vx)[:, 1]
        trials.append(
            {
                "config": dict(config),
                "metrics": metrics(tune.target.to_numpy(), p),
                "prediction": p,
                "history": getattr(estimator, "history", None),
                "selected_epochs": (
                    int(estimator.best_epoch) + 1
                    if family == "tabnet"
                    else int(estimator.best_epoch)
                    if family == "ft_transformer"
                    else None
                ),
            }
        )
    best = max(trials, key=lambda trial: trial["metrics"]["average_precision"])
    final_config = dict(best["config"])
    if best["selected_epochs"] is not None:
        final_config["epochs"] = best["selected_epochs"]
    if progress:
        progress(0, 1, f"{FAMILIES[family]} · 最终拟合与独立校准")
    development = frame[frame.split.isin(["D_fit", "D_tune"])]
    transform = make_preprocessor(fields, features).fit(development[features])
    groups = encoded_groups(transform, features)
    x = transform.transform(development[features]).astype(np.float32)
    estimator = fit_estimator(
        family,
        final_config,
        x,
        development.target.to_numpy(),
        groups,
        seed,
        profile,
        progress=(lambda a, b: progress(a, b, f"最终训练 {a}/{b}")) if progress else None,
    )
    reference = (
        development[features].sample(min(1500, len(development)), random_state=seed).reset_index(drop=True)
    )
    bundle = Bundle(
        uid(),
        dataset.task,
        features,
        fields,
        transform,
        estimator,
        None,
        0.5,
        reference,
        groups,
        family,
        seed,
    )
    cal = frame[frame.split == "D_cal"]
    cal_raw = logit(bundle.base_probability(cal[features])).reshape(-1, 1)
    bundle.calibrator = LogisticRegression(C=1e6, random_state=seed).fit(cal_raw, cal.target)
    threshold_set = frame[frame.split == "D_threshold"]
    threshold_p = bundle.probability(threshold_set[features])
    choices = [
        (float(t), f1_score(threshold_set.target, threshold_p >= t, zero_division=0))
        for t in np.linspace(0.05, 0.9, 86)
    ]
    bundle.threshold = max(choices, key=lambda item: (item[1], -abs(item[0] - 0.5)))[0]
    gate = frame[frame.split == "D_gate"]
    gate_p = bundle.probability(gate[features])
    gate_raw = bundle.base_probability(gate[features])
    payload = io.BytesIO()
    joblib.dump(bundle, payload, compress=3)
    path = settings().root / f"artifacts/models/{bundle.model_id}/bundle.joblib"
    atomic_bytes(path, payload.getvalue())
    transformed_names = transform.get_feature_names_out().tolist()
    importance = np.zeros(len(transformed_names))
    if hasattr(estimator, "feature_importances_"):
        importance = np.asarray(estimator.feature_importances_)
    elif hasattr(estimator, "coef_"):
        importance = np.abs(estimator.coef_[0])
    elif hasattr(estimator, "term_importances"):
        # Pairwise EBM terms are separately displayed in its native explanation.
        importance = np.asarray(estimator.term_importances())[: len(transformed_names)]
    global_importance = [
        {
            "key": key,
            "label": next(f["label"] for f in fields if f["key"] == key),
            "value": float(importance[indices].sum()),
        }
        for key, indices in groups.items()
    ]
    manifest = plain(
        {
            "format": 2,
            "model_id": bundle.model_id,
            "dataset_id": dataset.id,
            "dataset_checksum": dataset.checksum,
            "family": family,
            "name": FAMILIES[family],
            "seed": seed,
            "profile": profile,
            "created_at": now(),
            "threshold": bundle.threshold,
            "feature_names": features,
            "encoded_names": transformed_names,
            "encoded_groups": groups,
            "background_hash": digest(reference.to_dict("records")),
            "positive_label": dataset.profile["positive_label"],
            "negative_label": dataset.profile["negative_label"],
            "config": final_config,
            "refit_epoch_policy": "D_tune selected epoch, fixed during fit+tune refit"
            if family in {"tabnet", "ft_transformer"}
            else None,
            "metrics": metrics(gate.target.to_numpy(), gate_p, bundle.threshold),
            "base_metrics": metrics(gate.target.to_numpy(), gate_raw, bundle.threshold),
            "evaluation_split": "D_gate",
            "evaluation_note": "开发策略留出；非封存最终测试",
            "selection_metrics": best["metrics"],
            "selection_split": "D_tune_before_refit",
            "trials": [{"config": t["config"], "metrics": t["metrics"]} for t in trials],
            "training_seconds": time.perf_counter() - started,
            "size_bytes": path.stat().st_size,
            "global_importance": sorted(global_importance, key=lambda v: v["value"], reverse=True),
            "global_importance_kind": "model_native; magnitudes not comparable across models",
            "capabilities": {
                "native_path": family == "tree",
                "attention": family == "tabnet",
                "tree_shap": family in {"tree", "xgboost"},
                "probability_shap": True,
                "lime": True,
            },
            "runtime": {
                "python": platform.python_version(),
                "sklearn": version("scikit-learn"),
                "numpy": version("numpy"),
                "platform": platform.platform(),
            },
            "execution": execution_environment(device),
            "training_sources": training_sources,
            "calibration_diagnostics": {
                "slope": float(bundle.calibrator.coef_[0, 0]),
                "intercept": float(bundle.calibrator.intercept_[0]),
                "ranking_reversed": bool(bundle.calibrator.coef_[0, 0] < 0),
                "calibration_split": "D_cal",
                "note": "negative fitted slopes are retained and disclosed; no final-test-driven correction",
            },
            "test_unsealed": False,
            "variant_note": "independent ReGLU/pre-norm reproduction variant"
            if family == "ft_transformer"
            else None,
        }
    )
    atomic_json(path.with_name("manifest.json"), manifest)
    gate_result = gate[["row_id", "target"]].copy()
    gate_result["probability"] = gate_p
    gate_result.to_parquet(path.with_name("development_predictions.parquet"), index=False)
    # MLflow records real runs; a tracking failure is recorded, not disguised as success.
    try:
        from mingjian.tracking import record_training_run

        manifest["mlflow_run_id"] = record_training_run(dataset.task, manifest, path)
    except Exception as error:
        manifest["tracking_error"] = type(error).__name__ + ": " + str(error)[:200]
    atomic_json(path.with_name("manifest.json"), manifest)
    with transaction() as session:
        row = Model(
            id=bundle.model_id,
            dataset_id=dataset.id,
            family=family,
            name=FAMILIES[family],
            path=path.relative_to(settings().root).as_posix(),
            checksum=file_hash(path),
            manifest=manifest,
        )
        session.add(row)
        session.add(
            Experiment(
                dataset_id=dataset.id,
                kind="training",
                status="completed",
                path=path.parent.relative_to(settings().root).as_posix(),
                summary=manifest,
            )
        )
        session.flush()
        return row


def get_model(model_id: str) -> Model:
    with transaction() as session:
        model = session.get(Model, model_id)
        if not model:
            raise DomainError("model_not_found", "模型版本不存在", 404)
        return model


@lru_cache(maxsize=16)
def _load_bundle(path: str, checksum: str, mtime: int):
    full = (settings().root / path).resolve()
    if not full.is_relative_to(settings().root) or file_hash(full) != checksum:
        raise DomainError("model_integrity", "模型文件完整性校验失败", 409)
    # Only registered, internally created model packages are loaded. No API accepts pickle uploads.
    return joblib.load(full)


def load_bundle(model: Model) -> Bundle:
    path = settings().root / model.path
    return _load_bundle(model.path, model.checksum, path.stat().st_mtime_ns)


def validate_model(model: Model) -> dict:
    bundle = load_bundle(model)
    p = bundle.probability(bundle.reference.iloc[:32])
    again = bundle.probability(bundle.reference.iloc[:32][list(reversed(bundle.features))])
    report = {
        "finite": bool(np.isfinite(p).all()),
        "probability_range": bool(((p >= 0) & (p <= 1)).all()),
        "column_order_invariant": bool(np.allclose(p, again, atol=1e-8)),
        "hash_verified": True,
        "positive_class_verified": list(bundle.estimator.classes_) == [0, 1],
        "manifest_matches": model.id == bundle.model_id and model.manifest["threshold"] == bundle.threshold,
        "checked_at": now(),
    }
    if not all(v for k, v in report.items() if k != "checked_at"):
        raise DomainError("validation_failed", "模型发布前检查失败", 409, report)
    with transaction() as session:
        current = session.get(Model, model.id)
        if current.state != "published":
            current.state = "validated"
        current.manifest = {**current.manifest, "validation": report}
    return report


def publish_model(model_id: str, actor_id: str | None) -> Release:
    model = get_model(model_id)
    validation = validate_model(model)
    with transaction() as session:
        release = Release(
            dataset_id=model.dataset_id, model_id=model_id, actor_id=actor_id, validation=validation
        )
        session.add(release)
        session.flush()
        active = session.get(ActiveRelease, model.dataset_id)
        if active:
            active.release_id = release.id
        else:
            session.add(ActiveRelease(dataset_id=model.dataset_id, release_id=release.id))
        session.get(Model, model_id).state = "published"
        session.add(
            AuditEvent(
                actor_id=actor_id,
                kind="model.published",
                data={"model_id": model_id, "release_id": release.id},
            )
        )
        return release
