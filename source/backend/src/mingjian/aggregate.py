"""Prespecified study aggregation, crossed seed/case uncertainty and claim registry."""

import json

import numpy as np
import pandas as pd

from mingjian.common import atomic_json, file_hash, now
from mingjian.evaluation import resample_indices
from mingjian.experiments import selection_metrics
from mingjian.study import load_frozen_study, study_folder


def crossed_mean_interval(panel, row_ids, seed=2026, repeats=5000, temporal=False):
    """Crossed seed/case resampling, allowing structurally missing eligible cells."""
    panel = np.asarray(panel, dtype=float)
    finite = np.isfinite(panel)
    if panel.shape[1] == 0 or not finite.any(axis=1).all():
        return {
            "status": "undefined_insufficient_eligible_cases_for_a_seed",
            "mean_difference": None,
            "crossed_bootstrap_95": None,
            "familywise_interval_98_75": None,
            "observed_by_seed": finite.sum(axis=1).tolist(),
            "valid_repeats": 0,
        }
    rng = np.random.default_rng(seed)
    row_ids = np.asarray(row_ids, dtype=int)
    if temporal:
        _, inverse = np.unique((row_ids - 1) // 32, return_inverse=True)
        n_clusters = int(inverse.max()) + 1
    else:
        inverse = np.arange(panel.shape[1])
        n_clusters = panel.shape[1]
    distributions = []
    for _ in range(repeats):
        cluster_counts = np.bincount(rng.integers(0, n_clusters, n_clusters), minlength=n_clusters)
        weights = cluster_counts[inverse]
        denominators = (finite * weights).sum(axis=1)
        if np.any(denominators == 0):
            continue
        estimates = (np.nan_to_num(panel) * weights).sum(axis=1) / denominators
        distributions.append(float(estimates[rng.integers(0, panel.shape[0], panel.shape[0])].mean()))
    return interval_summary(np.nanmean(panel, axis=1), distributions, repeats, temporal)


def interval_summary(seed_effects, distribution, repeats, temporal):
    return {
        "mean_difference": float(np.mean(seed_effects)),
        "seed_effects": np.asarray(seed_effects).tolist(),
        "seed_sd": float(np.std(seed_effects, ddof=1)) if len(seed_effects) > 1 else None,
        "crossed_bootstrap_95": np.quantile(distribution, [0.025, 0.975]).tolist() if distribution else None,
        "familywise_interval_98_75": np.quantile(distribution, [0.00625, 0.99375]).tolist()
        if distribution
        else None,
        "valid_repeats": len(distribution),
        "requested_repeats": repeats,
        "case_resampling": "original-order blocks of 32" if temporal else "case",
        "seed_interpretation": "five training seeds sharing cases; not five independent populations",
        "multiplicity": "Bonferroni family of four primary comparisons: H1/H2 x credit/bank; equal-time and all other endpoints secondary",
    }


def crossed_review_interval(tables, seed=2026, repeats=5000, temporal=False, comparator="B3_no_explanation"):
    tables = [table.sort_values("row_id") for table in tables]
    ids = tables[0].row_id.to_numpy()
    if not all(np.array_equal(ids, table.row_id.to_numpy()) for table in tables):
        raise ValueError("Full final review case IDs must align across seeds")
    n, count = len(ids), len(tables)
    arrays = [
        (t.error.to_numpy(), t.B5_explanation_enhanced.to_numpy(), t[comparator].to_numpy()) for t in tables
    ]

    def effect(triple, indices):
        error, full, baseline = triple
        if not error[indices].sum():
            return None
        return (
            selection_metrics(error[indices], full[indices], 0.2)["error_capture"]
            - selection_metrics(error[indices], baseline[indices], 0.2)["error_capture"]
        )

    seed_effects = [effect(triple, np.arange(n)) for triple in arrays]
    if any(v is None for v in seed_effects):
        return {"status": "undefined_no_errors_for_a_seed", "seed_effects": seed_effects}
    rng = np.random.default_rng(seed)
    distribution = []
    for _ in range(repeats):
        indices = resample_indices(n, rng, 32 if temporal else 1)
        effects = [effect(triple, indices) for triple in arrays]
        if any(v is None for v in effects):
            continue
        distribution.append(float(np.asarray(effects)[rng.integers(0, count, count)].mean()))
    return {
        **interval_summary(seed_effects, distribution, repeats, temporal),
        "primary_q": 0.2,
        "comparator": comparator,
        "n_unique_cases": n,
    }


def aggregate_study(study_id):
    frozen = load_frozen_study(study_id)
    folder = study_folder(study_id)
    root = folder.parents[2]
    state = json.loads((folder / "final-state.json").read_text(encoding="utf-8"))
    config = frozen["config"]

    def result(key):
        if key not in state["runs"]:
            raise ValueError("Formal run incomplete: " + key)
        path = root / state["runs"][key]["path"]
        manifest = json.loads((path / "artifact_manifest.json").read_text(encoding="utf-8"))
        for name, checksum in manifest["files"].items():
            if file_hash(path / name) != checksum:
                raise ValueError("Formal result integrity failure: " + name)
        return path, json.loads((path / "summary.json").read_text(encoding="utf-8"))

    records, reviews, counterfactuals, claims = [], {}, {}, []
    for task in config["datasets"]:
        family = frozen["selected_families"][task]
        tables = []
        cf_tables = {"equal_calls": [], "equal_time": []}
        for seed in config["seeds"]:
            for candidate_family in config["families"]:
                _, summary = result(f"{task}/{candidate_family}/{seed}/final_evaluation/equal_calls")
                records.append(
                    {
                        "task": task,
                        "family": candidate_family,
                        "seed": seed,
                        **{
                            k: summary["metrics"][k]
                            for k in (
                                "average_precision",
                                "roc_auc",
                                "f1",
                                "balanced_accuracy",
                                "brier",
                                "log_loss",
                            )
                        },
                        "n": summary["metrics"]["n"],
                    }
                )
            path, review = result(f"{task}/{family}/{seed}/review/equal_calls")
            tables.append(pd.read_parquet(path / "review_ranking_results.parquet"))
            for regime in cf_tables:
                path, cf = result(f"{task}/{family}/{seed}/counterfactual/{regime}")
                table = pd.read_parquet(path / "counterfactual_attempts.parquet")
                cf_tables[regime].append(table)
            for suite in ("explanation", "attention"):
                selected_family = family if suite == "explanation" else "tabnet"
                _, audit = result(f"{task}/{selected_family}/{seed}/{suite}/equal_calls")
                expected = config[suite]["n_cases"]
                if audit["n"] < min(expected, int(frozen["datasets"][task].get("test_n", expected))):
                    raise ValueError("Formal audit size below frozen specification")
        reviews[task] = {
            "B5_minus_B3": crossed_review_interval(tables, temporal=task == "bank"),
            "B5_minus_B4": crossed_review_interval(
                tables, temporal=task == "bank", comparator="B4_random_features"
            ),
        }
        h1 = reviews[task]["B5_minus_B3"].get("familywise_interval_98_75")
        noise_control = reviews[task]["B5_minus_B4"].get("crossed_bootstrap_95")
        claims.append(
            {
                "id": "H1-" + task,
                "endpoint": "mean seed error capture difference at q20, B5-B3",
                "status": "supported_for_frozen_endpoint"
                if h1 and h1[0] > 0 and noise_control and noise_control[0] > 0
                else "not_established",
                "additional_control": "B4 matched random descriptors and missingness; specificity requires its descriptive paired interval above zero",
                "evidence": reviews[task],
            }
        )
        counterfactuals[task] = {}
        for regime, frames in cf_tables.items():
            endpoints = {}
            for endpoint in ("success", "stability_weighted_coverage", "version_weighted_coverage"):
                differences = []
                for table in frames:
                    if table.empty:
                        differences.append(pd.Series(dtype=float, name=len(differences)))
                        continue
                    pivot = table.pivot(index="row_id", columns="method", values=endpoint)
                    paired = pivot[["C5_full", "C3_beam"]].dropna().astype(float)
                    differences.append((paired.C5_full - paired.C3_beam).rename(len(differences)))
                panel = pd.concat(differences, axis=1).sort_index()
                endpoints[endpoint] = crossed_mean_interval(
                    panel.to_numpy().T, panel.index.to_numpy(), temporal=task == "bank"
                )
            counterfactuals[task][regime] = endpoints
        h2 = counterfactuals[task]["equal_calls"]["stability_weighted_coverage"]["familywise_interval_98_75"]
        claims.append(
            {
                "id": "H2-" + task,
                "endpoint": "C5-C3 independent input-stress validity weighted by coverage; all failed cases zero",
                "status": "supported_for_frozen_endpoint" if h2 and h2[0] > 0 else "not_established",
                "limits": "not a universal superiority claim; DiCE baselines, version validity, coverage, distances and generation/audit costs must also be disclosed",
                "evidence": counterfactuals[task],
            }
        )
    performance = pd.DataFrame(records)
    performance.to_parquet(folder / "final_prediction_by_seed.parquet", index=False)
    summary = {
        "study_id": study_id,
        "at": now(),
        "prediction_by_seed": records,
        "review_comparisons": reviews,
        "counterfactual_comparisons": counterfactuals,
        "claim_registry": claims,
        "report_and_slides": "deferred_pending_user_engineering_review",
    }
    atomic_json(folder / "study-summary.json", summary)
    atomic_json(folder / "claim-registry.json", claims)
    return summary
