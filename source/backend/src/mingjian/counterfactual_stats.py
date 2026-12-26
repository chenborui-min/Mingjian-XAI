"""Paired comparisons keep unsuccessful requests in every coverage denominator."""

import numpy as np
import pandas as pd

from mingjian.evaluation import resample_indices


def counterfactual_statistics(rows, seed, temporal=False, repeats=1000):
    frame = pd.DataFrame(rows)
    summaries = []
    for method, group in frame.groupby("method", sort=True):
        succeeded = group[group.success]
        record = {
            "method": method,
            "attempted": len(group),
            "coverage": float(group.success.mean()),
            "failed": int((~group.success).sum()),
        }
        for column in (
            "independent_stress_validity",
            "model_update_validity",
            "distance",
            "calls",
            "audit_calls",
            "seconds",
            "generation_seconds",
        ):
            values = (
                pd.to_numeric(group[column], errors="coerce") if column in group else pd.Series(dtype=float)
            )
            finite = values[np.isfinite(values)]
            record["mean_" + column] = float(finite.mean()) if len(finite) else None
            record["median_" + column] = float(finite.median()) if len(finite) else None
            record["observed_" + column] = len(finite)
        record["conditional_quality_note"] = (
            f"validity/distance conditional on {len(succeeded)} successes; failures retained in coverage"
        )
        summaries.append(record)
    primary = []
    rng = np.random.default_rng(seed)
    block = 32 if temporal else 1
    if {"C5_full", "C3_beam"}.issubset(set(frame.method)):
        for column in ("success", "stability_weighted_coverage", "version_weighted_coverage"):
            if column not in frame:
                continue
            pivot = frame.pivot(index="row_id", columns="method", values=column).sort_index()
            paired = pivot[["C5_full", "C3_beam"]].dropna().astype(float)
            if not len(paired):
                continue
            differences = (paired.C5_full - paired.C3_beam).to_numpy()
            if temporal:
                labels = (paired.index.to_numpy(dtype=int) - 1) // 32
                grouped = (
                    pd.DataFrame({"block": labels, "difference": differences})
                    .groupby("block")
                    .difference.agg(["sum", "count"])
                )
                sums, counts = grouped["sum"].to_numpy(), grouped["count"].to_numpy()
                distribution = []
                for _ in range(repeats):
                    sampled = rng.integers(0, len(grouped), len(grouped))
                    distribution.append(float(sums[sampled].sum() / counts[sampled].sum()))
            else:
                distribution = [
                    float(differences[resample_indices(len(differences), rng, block)].mean())
                    for _ in range(repeats)
                ]
            primary.append(
                {
                    "metric": column,
                    "difference_C5_minus_C3": float(differences.mean()),
                    "percentile_95": np.quantile(distribution, [0.025, 0.975]).tolist(),
                    "paired_cases": len(paired),
                    "resampling_unit": "case"
                    if not temporal
                    else "nonoverlapping blocks of 32 original official row_ids including sparse sampled cases",
                    "note": "no candidate selection uses independent audit outcomes",
                }
            )
    return {"summaries": summaries, "paired_comparisons": primary}
