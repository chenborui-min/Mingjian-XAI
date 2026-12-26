"""Static evidence figures; source tables and transformations remain in each run."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from mingjian.common import atomic_json, file_hash

STYLE = {
    "font.family": "DejaVu Sans",
    "font.size": 10,
    "axes.labelsize": 10,
    "axes.titlesize": 11,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.edgecolor": "#a0adb5",
    "axes.labelcolor": "#314751",
    "xtick.color": "#607780",
    "ytick.color": "#607780",
    "grid.alpha": 0.18,
    "figure.facecolor": "white",
    "savefig.facecolor": "white",
    "svg.fonttype": "path",
}
PALETTE = ["#267c75", "#526fa9", "#a56631", "#7d5797", "#3f7c95", "#a34f67", "#606d78", "#96782c", "#5b7f45"]


def save(fig, path: Path, name: str, caption: str):
    out = path / "figures"
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for extension in ("png", "svg"):
        target = out / f"{name}.{extension}"
        fig.savefig(target, dpi=220, facecolor="white", bbox_inches=None)
        files.append({"name": target.name, "sha256": file_hash(target), "bytes": target.stat().st_size})
    plt.close(fig)
    atomic_json(
        out / f"{name}.provenance.json",
        {
            "caption": caption,
            "files": files,
            "physical_inches": fig.get_size_inches().tolist(),
            "dpi_png": 220,
            "source": "../summary.json and per-case/per-observation tables",
            "publisher_profile": "not specified",
            "render_review": "pending until visually inspected",
        },
    )


def plot_experiment(path: Path, summary: dict):
    suffix = "Final test" if summary["split"] == "D_test" else "Development check"
    with plt.rc_context(STYLE):
        if summary["suite"] == "final_evaluation":
            scores = summary["metrics"]
            fig, axes = plt.subplots(1, 3, figsize=(12.8, 3.9), layout="constrained")
            axes[0].plot(
                scores["pr_curve"]["recall"],
                scores["pr_curve"]["precision"],
                color=PALETTE[0],
                label=f"AP={scores['average_precision']:.3f}",
            )
            axes[0].axhline(scores["positive_rate"], color=PALETTE[2], ls="--", label="Positive prevalence")
            axes[0].set(xlabel="Recall", ylabel="Precision", xlim=(0, 1), ylim=(0, 1))
            axes[0].legend(fontsize=8)
            axes[1].plot(scores["roc_curve"]["fpr"], scores["roc_curve"]["tpr"], color=PALETTE[1])
            axes[1].plot([0, 1], [0, 1], ls="--", color="#88989f")
            axes[1].set(xlabel="False positive rate", ylabel="True positive rate", xlim=(0, 1), ylim=(0, 1))
            bins = scores["calibration"]
            axes[2].plot(
                [b["prediction"] if b["count"] else np.nan for b in bins],
                [b["observed"] if b["count"] else np.nan for b in bins],
                "o-",
                color=PALETTE[0],
            )
            axes[2].plot([0, 1], [0, 1], ls="--", color="#88989f")
            axes[2].set(
                xlabel="Mean predicted probability",
                ylabel="Observed positive fraction",
                xlim=(0, 1),
                ylim=(0, 1),
            )
            fig.suptitle(f"{suffix} | n={scores['n']} | threshold={scores['threshold']:.2f}")
            save(
                fig,
                path,
                "F03_F04_predictive_performance",
                "All held-out cases. Calibration uses 10 fixed-width bins; empty bins remain gaps.",
            )
        elif summary["suite"] == "review":
            frame = pd.DataFrame(summary["operating_points"])
            fig, axes = plt.subplots(1, 2, figsize=(11, 4.2), layout="constrained")
            for index, (method, group) in enumerate(frame.groupby("method", sort=False)):
                axes[0].plot(
                    group.review_fraction,
                    group.error_capture,
                    marker="o",
                    ms=4,
                    color=PALETTE[index % len(PALETTE)],
                    ls="--" if method.startswith("ablate") else "-",
                    label=method,
                )
                axes[1].plot(
                    1 - group.review_fraction,
                    group.retained_error_rate,
                    marker="s",
                    ms=4,
                    color=PALETTE[index % len(PALETTE)],
                    ls="--" if method.startswith("ablate") else "-",
                )
            axes[0].set(xlabel="Reviewed case fraction", ylabel="Captured model-error fraction", ylim=(0, 1))
            axes[1].set(
                xlabel="Retained model-prediction fraction",
                ylabel="Error rate among retained predictions",
                ylim=(0, 1),
            )
            fig.legend(loc="outside lower center", ncol=3, fontsize=7)
            fig.suptitle(
                f"{suffix} | n={summary['n_evaluation']} | errors={summary['evaluation_error_count']}"
            )
            save(
                fig,
                path,
                "F12_review_selection",
                "Fixed ranking, no assumed human correction. Cases are the unit; intervals are in summary.json.",
            )
        elif summary["suite"] == "explanation":
            items = sorted(summary["mean_absolute_shap"], key=lambda row: row["value"])[-12:]
            fig, axes = plt.subplots(1, 2, figsize=(11, 4.8), layout="constrained")
            axes[0].barh([r["key"] for r in items], [r["value"] for r in items], color=PALETTE[0])
            axes[0].set(xlabel="Mean absolute calibrated-probability SHAP", xlim=(0, None))
            rows = summary["diagnostic_rows"]
            axes[1].scatter(
                [r["lime_mae"] for r in rows],
                [r["min_jaccard"] for r in rows],
                color=PALETTE[1],
                alpha=0.65,
                marker="o",
                s=26,
            )
            axes[1].set(
                xlabel="Independent local-surrogate weighted MAE",
                ylabel="Minimum repeated top-5 Jaccard",
                ylim=(-0.03, 1.03),
                xlim=(0, None),
            )
            fig.suptitle(
                f"{suffix} | successful={summary['succeeded']}/{summary['attempted']}; failures preserved"
            )
            save(
                fig,
                path,
                "F05_F09_explanation_audit",
                "Observed-reference LIME evaluation; repeated SHAP seeds, fixed reference. No causal interpretation.",
            )
        elif summary["suite"] == "counterfactual":
            frame = pd.DataFrame(summary["rows"])
            fig, axes = plt.subplots(1, 2, figsize=(11, 4.2), layout="constrained")
            groups = list(frame.groupby("method", sort=False))
            axes[0].bar(
                range(len(groups)), [g.success.mean() for _, g in groups], color=PALETTE[: len(groups)]
            )
            axes[0].set(
                xticks=range(len(groups)),
                xticklabels=[
                    {
                        "C0_nearest": "C0\nNearest",
                        "C1_dice_random": "C1\nDiCE\nrandom",
                        "C2_dice_genetic": "C2\nDiCE\ngenetic",
                        "C3_beam": "C3\nBeam",
                        "C4_support": "C4\n+Support",
                        "C5_full": "C5\nFull",
                    }.get(name, name)
                    for name, _ in groups
                ],
                ylabel="Case coverage (includes failed attempts)",
                ylim=(0, 1),
            )
            for index, (method, group) in enumerate(groups):
                valid = group[group.success]
                if len(valid):
                    axes[1].scatter(
                        valid.distance,
                        valid.independent_stress_validity,
                        label=method,
                        color=PALETTE[index],
                        marker=["o", "s", "^", "D", "v", "P"][index],
                        alpha=0.65,
                    )
            axes[1].set(
                xlabel="Normalized change distance",
                ylabel="Independent stress validity",
                xlim=(0, None),
                ylim=(-0.03, 1.03),
            )
            axes[1].legend(fontsize=7)
            fig.suptitle(f"{suffix} | per-case outcomes; no causal-action claims")
            save(
                fig,
                path,
                "F10_F11_counterfactual_comparison",
                "Coverage denominator includes all attempts. Cost scatter includes successes only, not a paired-cost proof.",
            )
        elif summary["suite"] == "attention":
            frame = pd.DataFrame(summary["rows"])
            fig, ax = plt.subplots(figsize=(7.2, 4.5), layout="constrained")
            for index, (method, group) in enumerate(frame.groupby("method")):
                data = group.groupby("replaced_fields").mean(numeric_only=True)
                ax.plot(
                    data.index,
                    data.mean_absolute_probability_change,
                    marker=["o", "s", "^"][index],
                    color=PALETTE[index],
                    label=method,
                )
            ax.set(
                xlabel="Number of replaced original fields",
                ylabel="Mean absolute probability change",
                ylim=(0, None),
            )
            ax.legend()
            ax.set_title(f"{suffix} | same TabNet, same donor policy")
            save(
                fig,
                path,
                "F08_attention_perturbation",
                "Feature replacement with observed training donors. Attention is tested, not assumed causal.",
            )
