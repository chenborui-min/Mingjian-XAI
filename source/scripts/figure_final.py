"""Figures using only completed, manifest-verified frozen final-study results."""

import json

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from figure_common import COLORS, STYLE
from mingjian.common import file_hash
from mingjian.data import get_dataset
from mingjian.study import load_frozen_study


class FinalData:
    def __init__(self, writer):
        self.writer = writer
        self.folder = writer.root / "artifacts/studies" / writer.study_id
        self.frozen = load_frozen_study(writer.study_id)
        self.config = self.frozen["config"]
        self.state = json.loads((self.folder / "final-state.json").read_text(encoding="utf-8"))
        self.summary = json.loads((self.folder / "study-summary.json").read_text(encoding="utf-8"))

    def run(self, task, family, seed, suite, regime="equal_calls"):
        key = f"{task}/{family}/{seed}/{suite}/{regime}"
        path = self.writer.root / self.state["runs"][key]["path"]
        manifest = json.loads((path / "artifact_manifest.json").read_text(encoding="utf-8"))
        self.check(path / "summary.json", path, manifest)
        return path, json.loads((path / "summary.json").read_text(encoding="utf-8")), manifest

    @staticmethod
    def check(file, folder, manifest):
        if manifest["files"].get(file.relative_to(folder).as_posix()) != file_hash(file):
            raise RuntimeError("Consumed final figure source failed its frozen run manifest: " + str(file))


def prediction_figures(writer, study):
    sources, details = [], {}
    tasks, families, seeds = study.config["datasets"], study.config["families"], study.config["seeds"]
    representative = seeds[0]
    with plt.rc_context(STYLE):
        fig, axes = plt.subplots(3, len(tasks), figsize=(12, 11.8), squeeze=False, layout="constrained")
        performance = pd.DataFrame(study.summary["prediction_by_seed"])
        for col, task in enumerate(tasks):
            values = [
                performance[
                    (performance.task == task) & (performance.family == family)
                ].average_precision.to_numpy()
                for family in families
            ]
            means = [np.mean(v) for v in values]
            deviations = [np.std(v, ddof=1) for v in values]
            axes[0, col].bar(range(len(families)), means, color=COLORS[: len(families)], alpha=0.7)
            axes[0, col].errorbar(
                range(len(families)), means, yerr=deviations, fmt="none", color="#333333", capsize=3
            )
            for x, points in enumerate(values):
                axes[0, col].scatter(
                    x + np.linspace(-0.16, 0.16, len(points)), points, color="#333333", s=17, zorder=3
                )
            axes[0, col].set(
                title=task.capitalize(),
                ylabel="Final average precision (mean +/- seed SD)",
                xticks=range(len(families)),
                xticklabels=families,
                ylim=(0, min(1, max(0.1, max(np.array(means) + deviations) * 1.2))),
            )
            axes[0, col].tick_params(axis="x", rotation=30, labelsize=8)
            details[task] = []
            for i, family in enumerate(families):
                path, result, manifest = study.run(task, family, representative, "final_evaluation")
                scores = result["metrics"]
                axes[1, col].plot(
                    scores["pr_curve"]["recall"],
                    scores["pr_curve"]["precision"],
                    color=COLORS[i],
                    label=family,
                )
                axes[2, col].plot(
                    scores["roc_curve"]["fpr"], scores["roc_curve"]["tpr"], color=COLORS[i], label=family
                )
                details[task].append({"family": family, "seed": representative, "metrics": scores})
                sources.append(path / "summary.json")
            axes[1, col].axhline(
                scores["positive_rate"], color="#777777", ls="--", lw=1, label="Positive prevalence"
            )
            axes[1, col].set(
                xlabel="Recall",
                ylabel="Precision",
                xlim=(0, 1),
                ylim=(0, 1),
                title=f"Predeclared representative seed {representative}",
            )
            axes[1, col].legend(frameon=False, fontsize=7.5, ncol=2)
            axes[2, col].plot([0, 1], [0, 1], color="#777777", ls="--")
            axes[2, col].set(
                xlabel="False positive rate",
                ylabel="True positive rate",
                xlim=(0, 1),
                ylim=(0, 1),
                title="Frozen-model ROC curves",
            )
        sources.append(study.folder / "study-summary.json")
        writer.save(
            "F03",
            fig,
            "All six families and all five seeds are retained. Top error bars show seed SD, not confidence intervals for independent populations. PR curves use the first predeclared seed, never the best test seed. Raw final predictions and conditional case/block metric intervals remain in their run directories.",
            {"prediction_by_seed": study.summary["prediction_by_seed"], "representative_curves": details},
            sources,
        )

        fig, axes = plt.subplots(2, len(tasks), figsize=(11.6, 8.2), squeeze=False, layout="constrained")
        details, sources = {}, []
        for col, task in enumerate(tasks):
            family = study.frozen["selected_families"][task]
            path, result, manifest = study.run(task, family, representative, "final_evaluation")
            table_path = path / "prediction_results.parquet"
            study.check(table_path, path, manifest)
            table = pd.read_parquet(table_path)
            bins = result["metrics"]["calibration"]
            axes[0, col].plot(
                [b["prediction"] if b["count"] else np.nan for b in bins],
                [b["observed"] if b["count"] else np.nan for b in bins],
                "o-",
                color=COLORS[0],
            )
            axes[0, col].plot([0, 1], [0, 1], ls="--", color="#777777")
            axes[0, col].set(
                title=f"{task} / {family} / seed {representative}",
                xlabel="Mean calibrated probability",
                ylabel="Observed positive fraction",
                xlim=(0, 1),
                ylim=(0, 1),
            )
            for target, color in ((0, COLORS[0]), (1, COLORS[1])):
                axes[1, col].hist(
                    table.loc[table.target == target, "probability"],
                    bins=np.linspace(0, 1, 26),
                    histtype="step",
                    color=color,
                    linewidth=1.5,
                    label=f"Class {target}",
                )
            axes[1, col].set(xlabel="Calibrated probability", ylabel="Records per bin", xlim=(0, 1))
            axes[1, col].legend(frameon=False)
            details[task] = {
                "model_id": result["model_id"],
                "metrics": result["metrics"],
                "predictions": table.to_dict("records"),
            }
            sources.extend([path / "summary.json", table_path])
        writer.save(
            "F04",
            fig,
            "Frozen selected families, representative seed 17, full final partitions. Reliability uses ten fixed-width bins and preserves empty-bin gaps; the histogram uses 25 equal bins and actual record counts.",
            details,
            sources,
        )


def feature_group(task, key):
    if task == "credit":
        if key.startswith("BILL_AMT"):
            return "Bill balances"
        if key.startswith("PAY_AMT"):
            return "Payment amounts"
        if key.startswith("PAY_"):
            return "Repayment statuses"
        if key == "LIMIT_BAL":
            return "Credit limit"
        if key in {"AGE", "SEX", "EDUCATION", "MARRIAGE"}:
            return "Demographics"
    else:
        if key in {"emp.var.rate", "cons.price.idx", "cons.conf.idx", "euribor3m", "nr.employed"}:
            return "Macroeconomic context"
        if key in {"campaign", "pdays", "previous", "poutcome"}:
            return "Campaign history"
        if key in {"contact", "month", "day_of_week"}:
            return "Contact context"
        if key in {"age", "job", "marital", "education", "default", "housing", "loan"}:
            return "Client profile"
    return "Other fields"


def explanation_figures(writer, study):
    tasks, seed = study.config["datasets"], study.config["seeds"][0]
    sources, details = [], {}
    with plt.rc_context(STYLE):
        fig, axes = plt.subplots(len(tasks), 2, figsize=(12.8, 10.2), squeeze=False, layout="constrained")
        for row, task in enumerate(tasks):
            family = study.frozen["selected_families"][task]
            path, summary, manifest = study.run(task, family, seed, "explanation")
            table_path = path / "explanation_audit.parquet"
            study.check(table_path, path, manifest)
            audit = pd.read_parquet(table_path)
            explanations = []
            for row_id in audit.row_id:
                file = path / f"cases/{int(row_id)}.json"
                study.check(file, path, manifest)
                explanations.append(json.loads(file.read_text(encoding="utf-8"))["probability_shap"])
                sources.append(file)
            keys = [v["key"] for v in explanations[0]["contributions"]]
            matrix = np.array([[v["contribution"] for v in e["contributions"]] for e in explanations])
            values = pd.DataFrame([{v["key"]: v["value"] for v in e["contributions"]} for e in explanations])
            dataset = get_dataset(study.frozen["datasets"][task]["id"])
            numeric = {f["key"] for f in dataset.profile["fields"] if f["type"] == "number"}
            selected = np.argsort(np.abs(matrix).mean(axis=0))[-12:]
            rng = np.random.default_rng(seed + 51001)
            image = None
            for y, index in enumerate(selected):
                x = matrix[:, index]
                width = np.ptp(x) / 60 if np.ptp(x) else 1
                bins = np.floor((x - x.min()) / width).astype(int)
                jitter = np.zeros(len(x))
                for value in np.unique(bins):
                    positions = np.flatnonzero(bins == value)
                    rng.shuffle(positions)
                    offsets = np.arange(len(positions))
                    offsets = ((offsets + 1) // 2) * np.where(offsets % 2, 1, -1)
                    jitter[positions] = offsets
                if np.max(abs(jitter)):
                    jitter *= 0.32 / np.max(abs(jitter))
                key = keys[index]
                if key in numeric:
                    colors = pd.to_numeric(values[key], errors="coerce").rank(pct=True).to_numpy()
                    image = axes[row, 0].scatter(
                        x,
                        y + jitter,
                        c=colors,
                        cmap="coolwarm",
                        vmin=0,
                        vmax=1,
                        s=8,
                        alpha=0.65,
                        rasterized=True,
                    )
                else:
                    axes[row, 0].scatter(x, y + jitter, color="#777777", s=8, alpha=0.5, rasterized=True)
            axes[row, 0].axvline(0, color="#888888", lw=0.8)
            axes[row, 0].set(
                yticks=range(len(selected)),
                yticklabels=[keys[i] for i in selected],
                xlabel="Calibrated-probability SHAP contribution",
                title=f"{task} | successful cases {len(explanations)}/{summary['attempted']}",
            )
            if image is not None:
                fig.colorbar(
                    image, ax=axes[row, 0], label="Within-field numerical value percentile", shrink=0.7
                )
            grouped = {}
            for index, key in enumerate(keys):
                group = feature_group(task, key)
                grouped[group] = grouped.get(group, np.zeros(len(matrix))) + matrix[:, index]
            importance = sorted(
                (
                    {"group": key, "mean_absolute_sum": float(abs(value).mean())}
                    for key, value in grouped.items()
                ),
                key=lambda v: v["mean_absolute_sum"],
            )
            axes[row, 1].barh(
                [v["group"] for v in importance],
                [v["mean_absolute_sum"] for v in importance],
                color=COLORS[0],
            )
            axes[row, 1].set(
                xlabel="Mean absolute within-case sum of field SHAP",
                title="Predeclared domain group overview",
                xlim=(0, None),
            )
            details[task] = {
                "model_id": summary["model_id"],
                "seed": seed,
                "keys": keys,
                "contributions": matrix,
                "feature_values": values.to_dict("records"),
                "groups": importance,
                "failures": summary["failures"],
            }
            sources.extend([table_path, path / "summary.json"])
        writer.save(
            "F05",
            fig,
            "Frozen selected models, first repeat of the predeclared representative seed. Beeswarm displacement only separates points vertically. Numerical features use within-feature percentile colors; categorical features are gray. Group importance sums original-field SHAP within each case before absolute averaging; it is not a separate coalition-SHAP estimator. Failed explanations remain in the recorded attempted denominator.",
            details,
            sources,
        )

        fig, axes = plt.subplots(1, len(tasks), figsize=(11.8, 4.8), squeeze=False, layout="constrained")
        details, sources = {}, []
        for col, task in enumerate(tasks):
            family = study.frozen["selected_families"][task]
            rows, failures = [], 0
            for i, current_seed in enumerate(study.config["seeds"]):
                path, summary, manifest = study.run(task, family, current_seed, "explanation")
                file = path / "explanation_audit.parquet"
                study.check(file, path, manifest)
                table = pd.read_parquet(file)
                axes[0, col].scatter(
                    table.lime_mae,
                    table.min_jaccard,
                    s=8,
                    alpha=0.35,
                    color=COLORS[i],
                    marker=("o", "s", "^", "D", "P")[i],
                    label=f"Seed {current_seed}",
                    rasterized=True,
                )
                rows.extend({"seed": current_seed, **v} for v in table.to_dict("records"))
                failures += len(summary["failures"])
                sources.extend([file, path / "summary.json"])
            axes[0, col].set(
                title=f"{task} | successes={len(rows)}, failures={failures}",
                xlabel="Independent LIME weighted MAE",
                ylabel="Minimum repeated top-5 SHAP Jaccard",
                ylim=(-0.04, 1.04),
                xlim=(0, None),
            )
            axes[0, col].legend(frameon=False, fontsize=8)
            details[task] = {"observations": rows, "failure_count": failures}
        writer.save(
            "F09",
            fig,
            "Ten repeated explanations per case in the frozen profile. Points are descriptive case/model observations, not independent populations; repeated training seeds and overlapping cases are not used as independent confidence-interval units.",
            details,
            sources,
        )


def counterfactual_figure(writer, study):
    details, sources = {}, []
    methods = study.config["counterfactual"]["methods"]
    with plt.rc_context(STYLE):
        fig, axes = plt.subplots(
            len(study.config["datasets"]), 3, figsize=(14, 8.5), squeeze=False, layout="constrained"
        )
        for row, task in enumerate(study.config["datasets"]):
            family = study.frozen["selected_families"][task]
            details[task] = {}
            for regime_index, regime in enumerate(("equal_calls", "equal_time")):
                frames = []
                for seed in study.config["seeds"]:
                    path, summary, manifest = study.run(task, family, seed, "counterfactual", regime)
                    file = path / "counterfactual_attempts.parquet"
                    study.check(file, path, manifest)
                    table = pd.read_parquet(file)
                    table["training_seed"] = seed
                    frames.append(table)
                    sources.extend([file, path / "summary.json"])
                all_rows = pd.concat(frames, ignore_index=True)
                details[task][regime] = all_rows.to_dict("records")
                color = COLORS[regime_index]
                for col, metric in enumerate(("success", "stability_weighted_coverage", "seconds")):
                    for x, method in enumerate(methods):
                        values = []
                        for table in frames:
                            if table.empty or "method" not in table:
                                values.append(np.nan)
                                continue
                            group = table[table.method == method]
                            values.append(
                                float(pd.to_numeric(group[metric], errors="coerce").mean())
                                if len(group) and metric in group
                                else np.nan
                            )
                        finite = np.asarray(values)[np.isfinite(values)]
                        if len(finite) == len(values):
                            mean = float(np.mean(values))
                            xpos = x + (regime_index - 0.5) * 0.25
                            axes[row, col].scatter(
                                xpos + np.linspace(-0.04, 0.04, len(values)),
                                values,
                                s=17,
                                color=color,
                                marker="o" if regime_index == 0 else "^",
                                alpha=0.6,
                            )
                            axes[row, col].plot(
                                [xpos - 0.08, xpos + 0.08],
                                [mean, mean],
                                color=color,
                                lw=2.2,
                                label=regime if x == 0 else None,
                            )
                        else:
                            axes[row, col].text(x, 0.03 if col < 2 else 0, "N/A", ha="center", fontsize=7)
                    axes[row, col].set(
                        xticks=range(len(methods)),
                        xticklabels=[m.split("_")[0] for m in methods],
                        xlabel="Counterfactual method",
                    )
                    if col < 2:
                        axes[row, col].set_ylim(-0.025, 1.04)
            axes[row, 0].set(title=task.capitalize(), ylabel="All-attempt candidate coverage")
            axes[row, 1].set(ylabel="All-attempt input-stress weighted coverage")
            axes[row, 2].set(ylabel="Mean total seconds / attempt", yscale="symlog")
            axes[row, 0].legend(frameon=False, fontsize=8)
        writer.save(
            "F11",
            fig,
            "All six methods, both frozen budget regimes and every attempted case. Dots show training-seed means; horizontal marks show their equal-weight mean. Failed attempts contribute zero to coverage and stress-weighted coverage. A seed with no eligible cases makes the corresponding estimand undefined. Total time includes generation and independent audit; detailed costs and statuses remain in the source table.",
            details,
            sources,
        )


def review_figures(writer, study):
    tasks, seeds = study.config["datasets"], study.config["seeds"]
    sources, details = [], {}
    with plt.rc_context(STYLE):
        fig, axes = plt.subplots(len(tasks), 3, figsize=(14, 8.2), squeeze=False, layout="constrained")
        for row, task in enumerate(tasks):
            family = study.frozen["selected_families"][task]
            frames = []
            for seed in seeds:
                path, result, _ = study.run(task, family, seed, "review")
                frames.append(pd.DataFrame(result["operating_points"]).assign(seed=seed))
                sources.append(path / "summary.json")
            frame = pd.concat(frames, ignore_index=True)
            details[task] = frame.to_dict("records")
            for index, (method, group) in enumerate(frame.groupby("method", sort=False)):
                summary = group.groupby("review_fraction")[["error_capture", "retained_error_rate"]].mean()
                label = (
                    method.replace("B0_random", "B0 random")
                    .replace("B1_entropy", "B1 entropy")
                    .replace("B2_threshold_distance", "B2 margin")
                    .replace("B3_no_explanation", "B3 basic")
                    .replace("B4_random_features", "B4 random descriptors")
                    .replace("B5_explanation_enhanced", "B5 explanation")
                    .replace("ablate_", "without ")
                    .replace("_", " ")
                )
                if not method.startswith("ablate"):
                    axes[row, 0].plot(
                        summary.index,
                        summary.error_capture,
                        "o-",
                        ms=3,
                        color=COLORS[index % len(COLORS)],
                        label=label,
                    )
                    axes[row, 1].plot(
                        1 - summary.index,
                        summary.retained_error_rate,
                        "o-",
                        ms=3,
                        color=COLORS[index % len(COLORS)],
                    )
                if method.startswith("ablate") or method.startswith("B5"):
                    axes[row, 2].plot(
                        summary.index,
                        summary.error_capture,
                        "o-",
                        ms=3,
                        color=COLORS[index % len(COLORS)],
                        label=label,
                    )
            axes[row, 0].set(
                title=task.capitalize(),
                xlabel="Reviewed fraction",
                ylabel="Captured model-error fraction",
                ylim=(0, 1),
            )
            axes[row, 1].set(
                xlabel="Retained model-prediction fraction",
                ylabel="Error rate among retained predictions",
                ylim=(0, 1),
            )
            axes[row, 2].set(
                title="Explanation-feature ablations",
                xlabel="Reviewed fraction",
                ylabel="Captured model-error fraction",
                ylim=(0, 1),
            )
            axes[row, 0].legend(frameon=False, fontsize=7.5)
            axes[row, 2].legend(frameon=False, fontsize=7.5)
        writer.save(
            "F12",
            fig,
            "All final cases, frozen D_rank/D_gate sorters and original thresholds; curves average five seed-specific operating points. Human corrections are not assumed. Formal paired uncertainty is in F15 and the study summary; no pointwise confidence bands are invented.",
            details,
            sources,
        )

        data = study.summary
        fig, axes = plt.subplots(1, 2, figsize=(11.4, 4.8), layout="constrained")
        fig.suptitle("98.75% familywise intervals: crossed training-seed / case bootstrap", fontsize=10)
        for index, endpoint in enumerate(("H1", "H2")):
            axis = axes[index]
            axis.axvline(0, color="#777777", ls="--", lw=1)
            for y, task in enumerate(tasks):
                estimate = (
                    data["review_comparisons"][task]["B5_minus_B3"]
                    if endpoint == "H1"
                    else data["counterfactual_comparisons"][task]["equal_calls"][
                        "stability_weighted_coverage"
                    ]
                )
                mean, interval = estimate.get("mean_difference"), estimate.get("familywise_interval_98_75")
                if mean is not None and interval is not None:
                    axis.hlines(y, interval[0] * 100, interval[1] * 100, color=COLORS[y], lw=2)
                    axis.scatter(mean * 100, y, color=COLORS[y], s=50, zorder=3)
                else:
                    axis.text(
                        0.04,
                        y,
                        "Undefined: insufficient eligible observations",
                        transform=axis.get_yaxis_transform(),
                        fontsize=8,
                    )
            axis.set(
                yticks=range(len(tasks)),
                yticklabels=tasks,
                ylim=(-0.6, len(tasks) - 0.4),
                xlabel="Paired difference (percentage points)",
                title="H1: B5 - B3 error capture"
                if endpoint == "H1"
                else "H2: C5 - C3 stress-weighted coverage",
            )
        writer.save(
            "F15",
            fig,
            "Four frozen primary comparisons use 98.75% Bonferroni familywise intervals from crossed training-seed/case resampling; bank resampling preserves official-order blocks. The zero line remains visible. H1 attribution additionally requires its matched-random-descriptor control; all claim statuses and secondary endpoints remain in the source summary.",
            data,
            [study.folder / "study-summary.json", study.folder / "claim-registry.json"],
        )

        fig, axes = plt.subplots(1, len(tasks), figsize=(12, 6.6), squeeze=False, layout="constrained")
        details, sources = {}, []
        representative = seeds[0]
        for col, task in enumerate(tasks):
            path, result, _ = study.run(
                task, study.frozen["selected_families"][task], representative, "review"
            )
            chosen = {"SEX", "AGE"} if task == "credit" else {"age", "contact"}
            groups = [g for g in result["groups"] if g["field"] in chosen]
            details[task] = {
                "all_groups": result["groups"],
                "plotted_fields": sorted(chosen),
                "seed": representative,
            }
            for y, group in enumerate(groups):
                interval = group["error_rate_interval_95"]
                if interval is not None:
                    axes[0, col].hlines(y, interval[0], interval[1], color=COLORS[0], lw=1.5)
                if group["error_rate"] is not None:
                    axes[0, col].scatter(
                        group["error_rate"],
                        y,
                        color=COLORS[0],
                        s=35,
                        label="Error rate, conditional 95% interval" if y == 0 else None,
                    )
                if group["review_fraction"] is not None:
                    axes[0, col].scatter(
                        group["review_fraction"],
                        y,
                        marker="s",
                        facecolors="none",
                        edgecolors=COLORS[1],
                        s=35,
                        label="B5 reviewed fraction" if y == 0 else None,
                    )
            labels = [f"{g['field']}={g['value']}  (n={g['n']}, +={g['positive']})" for g in groups]
            axes[0, col].set(
                yticks=range(len(groups)),
                yticklabels=labels,
                xlabel="Fraction",
                xlim=(0, 1),
                title=f"{task}, representative seed {representative}",
            )
            axes[0, col].invert_yaxis()
            axes[0, col].legend(
                frameon=False, fontsize=7.5, loc="upper center", bbox_to_anchor=(0.5, -0.13)
            )
            sources.append(path / "summary.json")
        writer.save(
            "F16",
            fig,
            "Predeclared overview fields: credit SEX/AGE, bank age/contact. Every audited group is retained in source JSON and run CSV/JSON. Error intervals condition on the representative fitted model and use case/block resampling; groups below n=30 retain estimates and counts but have no invented interval. This is a descriptive audit, not fairness certification.",
            details,
            sources,
        )


def final_figures(writer):
    folder = writer.root / "artifacts/studies" / writer.study_id
    codes = ["F03", "F04", "F05", "F09", "F11", "F12", "F15", "F16"]
    if not (folder / "study-summary.json").exists():
        writer.pending(
            codes, "Complete and aggregate all frozen formal runs before drawing final-study figures"
        )
        return
    study = FinalData(writer)
    prediction_figures(writer, study)
    explanation_figures(writer, study)
    counterfactual_figure(writer, study)
    review_figures(writer, study)
