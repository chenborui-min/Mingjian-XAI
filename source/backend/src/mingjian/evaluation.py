"""Paired case/block uncertainty and transparent descriptive group diagnostics."""

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score

from mingjian.models import metrics


def resample_indices(n, rng, block_size=1):
    if block_size == 1:
        return rng.integers(0, n, n)
    starts = rng.integers(0, n, int(np.ceil(n / block_size)))
    return np.concatenate([(s + np.arange(block_size)) % n for s in starts])[:n]


def prediction_intervals(y, p, threshold, seed=17, repeats=1000, block_size=1):
    y, p = np.asarray(y), np.asarray(p)
    rng = np.random.default_rng(seed)
    distributions = {"average_precision": [], "roc_auc": [], "brier": [], "f1": []}
    for _ in range(repeats):
        index = resample_indices(len(y), rng, block_size)
        a, b = y[index], p[index]
        if len(np.unique(a)) != 2:
            continue
        predicted = b >= threshold
        tp, fp, fn = np.sum(predicted & (a == 1)), np.sum(predicted & (a == 0)), np.sum(~predicted & (a == 1))
        distributions["average_precision"].append(float(average_precision_score(a, b)))
        distributions["roc_auc"].append(float(roc_auc_score(a, b)))
        distributions["brier"].append(float(np.mean((a - b) ** 2)))
        distributions["f1"].append(float(2 * tp / (2 * tp + fp + fn)) if 2 * tp + fp + fn else 0)
    return {
        "percentile_95": {
            name: np.quantile(values, [0.025, 0.975]).tolist() if values else None
            for name, values in distributions.items()
        },
        "requested_repeats": repeats,
        "valid_repeats": len(distributions["brier"]),
        "block_size": block_size,
        "resampling_unit": "case" if block_size == 1 else "circular contiguous official-order blocks",
        "interpretation": "conditional on this frozen trained model; seed variation reported separately",
    }


def group_masks(evaluation, task):
    columns = (
        ["SEX", "EDUCATION", "MARRIAGE"] if task == "credit" else ["marital", "education", "contact", "job"]
    )
    for field in columns:
        if field in evaluation:
            for value in sorted(evaluation[field].unique(), key=str):
                yield field, str(value), evaluation[field].to_numpy() == value
    age = "AGE" if task == "credit" else "age"
    if age in evaluation:
        values = evaluation[age].to_numpy()
        for lower, upper, label in [
            (0, 30, "under30"),
            (30, 45, "30to44"),
            (45, 60, "45to59"),
            (60, np.inf, "60plus"),
        ]:
            yield age, label, (values >= lower) & (values < upper)


def group_diagnostics(evaluation, task, p, threshold, seed, review_scores=None, repeats=1000):
    y = evaluation.target.to_numpy()
    errors = (p >= threshold) != y
    chosen = np.zeros(len(evaluation), dtype=bool)
    if review_scores is not None:
        chosen[np.argsort(-review_scores, kind="stable")[: max(1, int(round(0.2 * len(y))))]] = True
    rng = np.random.default_rng(seed)
    samples = [resample_indices(len(y), rng, 32 if task == "bank" else 1) for _ in range(repeats)]
    output = []
    for field, value, mask in group_masks(evaluation, task):
        n, positives, error_count = int(mask.sum()), int(y[mask].sum()), int(errors[mask].sum())
        rates = []
        if n >= 30:
            for sample in samples:
                included = mask[sample]
                if included.any():
                    rates.append(float(errors[sample][included].mean()))
        output.append(
            {
                "field": field,
                "value": value,
                "n": n,
                "positive": positives,
                "negative": n - positives,
                "error_count": error_count,
                "error_rate": float(errors[mask].mean()) if n else None,
                "error_rate_interval_95": np.quantile(rates, [0.025, 0.975]).tolist() if rates else None,
                "interval_status": "insufficient_n_below_30"
                if n < 30
                else "case_bootstrap"
                if task == "credit"
                else "official_order_block_bootstrap_32",
                "review_count": int(chosen[mask].sum()) if review_scores is not None else None,
                "review_fraction": float(chosen[mask].mean()) if n and review_scores is not None else None,
                "error_capture": float((chosen & errors & mask).sum() / error_count)
                if error_count and review_scores is not None
                else None,
                "note": "descriptive subgroup audit; neither causal attribution nor fairness certification",
            }
        )
    return output


def prediction_evaluation(bundle, evaluation, dataset, path, seed):
    p = bundle.probability(evaluation[bundle.features])
    raw = bundle.base_probability(evaluation[bundle.features])
    output = evaluation[["row_id", "target"]].copy()
    output["probability"], output["base_probability"] = p, raw
    output.to_parquet(path / "prediction_results.parquet", index=False)
    block = 32 if dataset.task == "bank" else 1
    groups = group_diagnostics(evaluation, dataset.task, p, bundle.threshold, seed)
    pd.DataFrame(groups).to_json(path / "group_diagnostics.json", orient="records", force_ascii=False)
    pd.DataFrame(groups).to_csv(path / "group_diagnostics.csv", index=False)
    return {
        "metrics": metrics(evaluation.target.to_numpy(), p, bundle.threshold),
        "base_metrics": metrics(evaluation.target.to_numpy(), raw, bundle.threshold),
        "metric_intervals": prediction_intervals(
            evaluation.target.to_numpy(), p, bundle.threshold, seed, block_size=block
        ),
        "groups": groups,
        "majority_reference": float(max(evaluation.target.mean(), 1 - evaluation.target.mean())),
        "majority_reference_note": "observed test majority accuracy, descriptive only, not a tuned deployed predictor",
    }
