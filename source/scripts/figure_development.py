"""Truthful development, case, architecture and runtime evidence figures."""

import json

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from figure_common import COLORS, STYLE
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch
from mingjian.common import digest
from mingjian.db import AuditEvent, Case, Dataset, Evidence, Prediction, transaction
from sqlalchemy import select


def dataset_figure(writer):
    with transaction() as session:
        datasets = session.scalars(select(Dataset).order_by(Dataset.task)).all()
    datasets.sort(key=lambda d: (d.task != "credit", d.task))
    data = [
        {
            "task": d.task,
            "checksum": d.checksum,
            "positive_label": d.profile["positive_label"],
            "partitions": d.profile["partitions"],
        }
        for d in datasets
    ]
    with plt.rc_context(STYLE):
        fig, axes = plt.subplots(1, len(data), figsize=(12, 4.8), squeeze=False, layout="constrained")
        for axis, item in zip(axes[0], data, strict=True):
            parts = item["partitions"]
            order = [
                name
                for name in ("D_fit", "D_tune", "D_cal", "D_threshold", "D_rank", "D_gate", "D_test")
                if name in parts
            ]
            positive = np.array([parts[name]["positive"] for name in order])
            total = np.array([parts[name]["count"] for name in order])
            axis.bar(order, total - positive, color=COLORS[0], label="Negative class")
            axis.bar(order, positive, bottom=total - positive, color=COLORS[1], label="Positive class")
            for x, n in enumerate(total):
                axis.text(x, n, f"{n:,}", ha="center", va="bottom", fontsize=8)
            axis.set(title=item["task"].capitalize(), ylabel="Records", ylim=(0, total.max() * 1.15))
            axis.tick_params(axis="x", rotation=45)
            axis.legend(frameon=False, fontsize=8)
        writer.save(
            "F01",
            fig,
            "Import-time aggregate partition counts. Individual final outcome records remain sealed until study freeze; visible aggregates are disclosed in the protocol.",
            data,
        )


def architecture_figure(writer):
    nodes = [
        (0.03, 0.66, 0.24, 0.19, "React workbench\n8 pages / role-aware actions"),
        (0.37, 0.66, 0.24, 0.19, "FastAPI\nauth / CSRF / versions\nsynchronous prediction"),
        (0.72, 0.66, 0.24, 0.19, "PostgreSQL\ninputs / snapshots / outbox"),
        (0.03, 0.24, 0.24, 0.19, "Versioned artifacts\nmodels / data / evidence ZIP"),
        (0.37, 0.24, 0.24, 0.19, "Owned compute processes\nexplain / CF / train / audit"),
        (0.72, 0.24, 0.24, 0.19, "Redis + Celery\ndispatch / leases / recovery"),
    ]
    with plt.rc_context(STYLE):
        fig, axis = plt.subplots(figsize=(11.5, 5.2), layout="constrained")
        axis.set(xlim=(0, 1), ylim=(0, 1))
        axis.axis("off")
        for x, y, width, height, label in nodes:
            axis.add_patch(
                FancyBboxPatch(
                    (x, y), width, height, boxstyle="round,pad=.012", facecolor="#eff5f8", edgecolor=COLORS[0]
                )
            )
            axis.text(x + width / 2, y + height / 2, label, ha="center", va="center", fontsize=10)
        edges = [
            ((0.28, 0.755), (0.35, 0.755)),
            ((0.62, 0.755), (0.70, 0.755)),
            ((0.84, 0.64), (0.84, 0.45)),
            ((0.70, 0.335), (0.63, 0.335)),
            ((0.35, 0.335), (0.29, 0.335)),
            ((0.60, 0.45), (0.74, 0.64)),
            ((0.26, 0.45), (0.38, 0.64)),
        ]
        for index, (start, end) in enumerate(edges):
            axis.add_patch(
                FancyArrowPatch(
                    start,
                    end,
                    arrowstyle="<->" if index in {0, 1, 4} else "-|>",
                    mutation_scale=15,
                    color="#536b79",
                )
            )
        axis.text(0.5, 0.96, "Mingjian: versioned decision evidence", ha="center", fontsize=15, weight="bold")
        axis.text(
            0.5,
            0.06,
            "Local mode: SQLite + the same owned-process job contract. Formal studies use a frozen protocol.",
            ha="center",
            fontsize=9,
        )
        writer.save(
            "F02",
            fig,
            "Architecture derived from the implemented interfaces and deployment services. Arrows describe data flow, not measured latency.",
            {
                "nodes": [n[-1] for n in nodes],
                "files": [
                    "compose.yaml",
                    "backend/src/mingjian/api.py",
                    "backend/src/mingjian/jobs.py",
                    "backend/src/mingjian/queue.py",
                ],
            },
            [
                writer.root / "compose.yaml",
                writer.root / "backend/src/mingjian/api.py",
                writer.root / "backend/src/mingjian/jobs.py",
            ],
        )


def case_data(writer):
    demo_path = writer.root / ".runtime/demo-cases.json"
    if not demo_path.exists():
        return []
    demo = json.loads(demo_path.read_text(encoding="utf-8"))
    output = []
    with transaction() as session:
        for row in demo:
            case = session.get(Case, row["case_id"])
            prediction = session.get(Prediction, row["prediction_id"])
            evidence = session.scalars(
                select(Evidence)
                .where(Evidence.prediction_id == prediction.id)
                .order_by(Evidence.created_at.desc())
            ).all()
            if digest(prediction.snapshot) != prediction.snapshot_hash:
                raise RuntimeError("Figure case prediction snapshot integrity failure")
            if any(digest(e.result) != e.checksum for e in evidence):
                raise RuntimeError("Figure case explanation/counterfactual integrity failure")
            events = session.scalars(
                select(AuditEvent).where(AuditEvent.case_id == case.id).order_by(AuditEvent.created_at)
            ).all()
            output.append(
                {
                    **row,
                    "input": case.input,
                    "snapshot": prediction.snapshot,
                    "evidence": [
                        {"id": e.id, "checksum": e.checksum, "kind": e.kind, "result": e.result}
                        for e in evidence
                    ],
                    "events": [{"kind": e.kind, "at": e.created_at, "data": e.data} for e in events],
                }
            )
    return output


def case_figures(writer):
    cases = case_data(writer)
    if not cases:
        writer.pending(["F06", "F07", "F08", "F10", "F13"], "Real D_gate demonstration cases are required")
        return
    with plt.rc_context(STYLE):
        example = next(
            c
            for c in cases
            if c["snapshot"]["task"] == "credit" and c["snapshot"]["model_family"] == "xgboost"
        )
        evidence = next(e for e in example["evidence"] if e["kind"] == "explanation")
        shap = evidence["result"]["probability_shap"]
        terms = sorted(shap["contributions"], key=lambda v: abs(v["contribution"]), reverse=True)
        kept = [{"key": r["key"], "contribution": r["contribution"]} for r in terms[:10]]
        if len(terms) > 10:
            kept.append(
                {"key": "Other fields (sum)", "contribution": sum(r["contribution"] for r in terms[10:])}
            )
        fig, axis = plt.subplots(figsize=(10.8, 4.8), layout="constrained")
        cumulative = shap["base_value"] * 100
        endpoints = [cumulative]
        axis.axhline(cumulative, color="#87959f", ls="--", lw=1, label=f"Background mean {cumulative:.2f}%")
        for i, term in enumerate(kept):
            change = term["contribution"] * 100
            axis.bar(
                i,
                abs(change),
                bottom=min(cumulative, cumulative + change),
                color=COLORS[1] if change > 0 else COLORS[0],
                width=0.68,
            )
            axis.text(
                i,
                cumulative + change,
                f"{change:+.2f}",
                ha="center",
                va="bottom" if change >= 0 else "top",
                fontsize=8,
            )
            cumulative += change
            endpoints.append(cumulative)
        axis.axhline(
            shap["target_value"] * 100,
            color=COLORS[2],
            ls=":",
            label=f"Case output {shap['target_value'] * 100:.2f}%",
        )
        axis.set(
            xticks=range(len(kept)),
            xticklabels=[v["key"] for v in kept],
            ylabel="Calibrated target-class probability (%)",
            title=f"D_gate case #{example['source_row']} | {example['snapshot']['model_family']} | additive contributions in percentage points",
        )
        axis.tick_params(axis="x", rotation=40)
        padding = max(0.6, np.ptp(endpoints) * 0.08)
        axis.set_ylim(min(endpoints) - padding, max(endpoints) + padding)
        axis.legend(frameon=False, fontsize=8)
        writer.save(
            "F06",
            fig,
            "Actual calibrated-probability SHAP. The ten largest absolute contributions and the exact sum of the remaining fields reconstruct the case output.",
            {"case": example, "evidence_id": evidence["id"], "display_terms": kept},
        )

        tree_case = next(c for c in cases if c["snapshot"]["model_family"] == "tree")
        native = next(e["result"]["native"] for e in tree_case["evidence"] if e["kind"] == "explanation")
        nodes = native["nodes"]
        fig, axis = plt.subplots(figsize=(10.4, max(4.5, len(nodes) * 0.72)), layout="constrained")
        axis.set(xlim=(0, 1), ylim=(0, len(nodes) + 0.4))
        axis.axis("off")
        for i, node in enumerate(nodes):
            y = len(nodes) - i - 0.5
            text = (
                f"Leaf {node['node']} | training records={node['samples']} | base p={node['base_probability']:.4f}"
                if node.get("leaf")
                else f"Node {node['node']} | {node['feature']} = {node['observed']:.3g} {node['branch']} {node['threshold']:.3g} | n={node['samples']}"
            )
            axis.add_patch(
                FancyBboxPatch(
                    (0.06, y - 0.23),
                    0.88,
                    0.46,
                    boxstyle="round,pad=.02",
                    facecolor="#eff5f8",
                    edgecolor=COLORS[0],
                )
            )
            axis.text(0.5, y, text, ha="center", va="center", fontsize=9)
            if i < len(nodes) - 1:
                axis.add_patch(
                    FancyArrowPatch(
                        (0.5, y - 0.27), (0.5, y - 0.72), arrowstyle="-|>", mutation_scale=14, color="#607780"
                    )
                )
        axis.set_title(
            f"Actual frozen tree path | D_gate row {tree_case['source_row']}\nBranch values are encoded features; the leaf output precedes separate calibration"
        )
        writer.save(
            "F07",
            fig,
            "Only the nodes actually visited by this case are shown; node thresholds and leaf statistics come from the frozen estimator.",
            {"case_id": tree_case["case_id"], "model_id": tree_case["model_id"], "native": native},
        )

        tabnet = next(c for c in cases if c["snapshot"]["model_family"] == "tabnet")
        native = next(e["result"]["native"] for e in tabnet["evidence"] if e["kind"] == "explanation")
        matrix = np.array([s["weights"] for s in native["steps"]])
        fig, axis = plt.subplots(figsize=(11.5, 4.5), layout="constrained")
        image = axis.imshow(matrix, aspect="auto", cmap="cividis", vmin=0)
        axis.set(
            xticks=range(len(native["features"])),
            xticklabels=native["features"],
            yticks=range(len(matrix)),
            yticklabels=[f"Step {s['step']}" for s in native["steps"]],
            title=f"Actual TabNet forward masks | D_gate row {tabnet['source_row']}",
        )
        axis.tick_params(axis="x", labelrotation=65, labelsize=8)
        fig.colorbar(image, ax=axis, label="Aggregated original-field mask weight")
        writer.save(
            "F08",
            fig,
            "Actual forward masks grouped from encoded columns to original fields. This describes the model computation; causal meaning is not inferred.",
            {"case_id": tabnet["case_id"], "model_id": tabnet["model_id"], "native": native},
        )

        counterfactual_figure(writer, example)
        events = example["events"][:14]
        times = pd.to_datetime([e["at"] for e in events], utc=True)
        fig, axis = plt.subplots(figsize=(11, 5.4), layout="constrained")
        axis.scatter(times, range(len(events)), color=COLORS[0], s=34)
        axis.set(
            yticks=range(len(events)),
            yticklabels=[e["kind"] for e in events],
            xlabel="Recorded UTC timestamp",
            title=f"First {len(events)} persisted events | D_gate case {example['case_id'][:8]}",
        )
        axis.invert_yaxis()
        fig.autofmt_xdate(rotation=25)
        writer.save(
            "F13",
            fig,
            "A real event timeline. Display order follows recorded times; repeated explanation and replay events remain visible and are not substituted for human labels.",
            {"case_id": example["case_id"], "prediction_snapshot": example["snapshot"], "events": events},
        )


def counterfactual_figure(writer, example):
    evidence = next(
        (
            e
            for e in example["evidence"]
            if e["kind"] == "counterfactual" and e["result"].get("selection_trace")
        ),
        None,
    )
    if evidence is None:
        writer.pending(["F10"], "A current real counterfactual with a saved selection shortlist is required")
        return
    result = evidence["result"]
    trace = result["selection_trace"]
    fig, axes = plt.subplots(
        1, 2, figsize=(12.2, 5.1), layout="constrained", gridspec_kw={"width_ratios": [1.15, 1]}
    )
    states = list(dict.fromkeys(r["selection_status"] for r in trace))
    for i, state in enumerate(states):
        rows = [
            r
            for r in trace
            if r["selection_status"] == state and r.get("screening_input_validity") is not None
        ]
        if rows:
            axes[0].scatter(
                [r["distance"] for r in rows],
                [r["screening_input_validity"] for r in rows],
                color=COLORS[i],
                marker={"selected": "*", "pareto_dominated": "x"}.get(state, "o"),
                s=45,
                label=state.replace("_", " "),
            )
    axes[0].set(
        xlabel="MAD-scaled change distance",
        ylabel="Six-scenario screening validity",
        ylim=(-0.04, 1.04),
        title="Saved shortlist and frozen selection",
    )
    handles, _ = axes[0].get_legend_handles_labels()
    if handles:
        axes[0].legend(frameon=False, fontsize=8)
    axes[1].axis("off")
    first = result["candidates"][0] if result["candidates"] else None
    changes = first["changes"] if first else []
    rows = [[r["key"], str(r["before"]), str(r["after"])] for r in changes]
    if rows:
        table = axes[1].table(
            cellText=rows, colLabels=["Field", "Original", "Candidate 1"], cellLoc="center", loc="center"
        )
        table.auto_set_font_size(False)
        table.set_fontsize(9)
        table.scale(1, 1.7)
    else:
        axes[1].text(0.5, 0.5, "No returned candidate", ha="center")
    axes[1].set_title("Recorded field changes (original units)")
    fig.suptitle(
        f"Historical comparison | p={result['original_probability']:.3f} | target={result['target_boundary']:.3f} | {len(trace)} shortlisted"
    )
    writer.save(
        "F10",
        fig,
        "All shortlisted candidates and their saved selection reasons are retained in the source JSON. The two plotted objectives do not replace the four-objective Pareto rule. Candidate 1 was frozen before its independent audit. Missing screening results are preserved as missing.",
        {"case_id": example["case_id"], "evidence_id": evidence["id"], "counterfactual": result},
    )


def budget_figure(writer, config):
    state_path = writer.root / f"artifacts/studies/{writer.study_id}/development-state.json"
    if not state_path.exists():
        writer.pending(["F17"], "Complete development evidence first")
        return
    state = json.loads(state_path.read_text(encoding="utf-8"))
    data, sources = [], [state_path]
    for task in config["datasets"]:
        candidates = list(
            (writer.root / "artifacts/engineering/explanation-cost").glob("*/" + "*" + "/manifest.json")
        )
        matches = []
        for path in candidates:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            if manifest["source_hash"] == state["source_hash"]:
                rows = pd.read_parquet(path.parent / "measured_prediction_costs.parquet")
                if rows.iloc[0].task == task:
                    matches.append((path, rows))
        if not matches:
            writer.pending(["F17"], "Current development measured-query audit not finished for " + task)
            return
        manifest_path, costs = matches[0]
        stability_path = manifest_path.parent / "stability_budget_curve.parquet"
        stability = pd.read_parquet(stability_path)
        data.append(
            {"task": task, "costs": costs.to_dict("records"), "stability": stability.to_dict("records")}
        )
        sources.extend(
            [manifest_path, manifest_path.parent / "measured_prediction_costs.parquet", stability_path]
        )
    with plt.rc_context(STYLE):
        fig, axes = plt.subplots(2, len(data), figsize=(11.6, 7.8), squeeze=False, layout="constrained")
        for col, item in enumerate(data):
            stability = pd.DataFrame(item["stability"])
            costs = pd.DataFrame(item["costs"])
            grouped = stability.groupby("permutations").top5_jaccard.agg(["mean", "std"])
            axes[0, col].errorbar(
                grouped.index, grouped["mean"], yerr=grouped["std"], marker="o", color=COLORS[0], capsize=3
            )
            axes[0, col].set(
                title=item["task"].capitalize(),
                ylabel="Repeated top-5 Jaccard (mean +/- case SD)",
                xlabel="Permutation rounds",
                ylim=(-0.05, 1.05),
            )
            per_case = (
                costs[costs.method == "SHAP"]
                .groupby(["row_id", "permutations"])[["prediction_rows", "seconds"]]
                .sum()
                .reset_index()
            )
            grouped = per_case.groupby("permutations")[["prediction_rows", "seconds"]].mean()
            axes[1, col].plot(
                grouped.index, grouped.prediction_rows, "o-", color=COLORS[0], label="Actual prediction rows"
            )
            other = axes[1, col].twinx()
            other.plot(grouped.index, grouped.seconds, "s--", color=COLORS[1], label="Wall time")
            axes[1, col].set(
                xlabel="Permutation rounds", ylabel="Prediction rows / 3 repeats", ylim=(0, None)
            )
            other.set(ylabel="Seconds / 3 repeats", ylim=(0, None))
            axes[1, col].legend(loc="upper left", frameon=False, fontsize=8)
            other.legend(loc="lower right", frameon=False, fontsize=8)
        writer.save(
            "F17",
            fig,
            "D_tune, 24 cases per dataset and three repeats per budget. Top-5 stability is descriptive; error bars are case SD. Prediction rows and wall time are instrumented, including target/additivity checks. Separate 1,000-sample LIME costs remain in the source table; this is not the ten-repeat final-study profile.",
            data,
            sources,
        )


def performance_figure(writer):
    path = writer.root / ".runtime/verification/api-performance.json"
    if not path.exists():
        writer.pending(["F14"], "Actual isolated deployment HTTP benchmark has not completed")
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data.get("finished_at"):
        writer.pending(["F14"], "HTTP benchmark is still in progress")
        return
    with plt.rc_context(STYLE):
        fig, axes = plt.subplots(1, 2, figsize=(11.5, 4.8), layout="constrained")
        for i, (task, item) in enumerate(data["datasets"].items()):
            levels = [1, 4, 8]
            axes[0].plot(
                levels,
                [item["warm_predictions"][str(c)]["p95_ms"] for c in levels],
                "o-",
                color=COLORS[i],
                label=task,
            )
            explanation = item["uncached_standard_explanation"]
            compute = explanation["compute_seconds"]
            total = explanation["end_to_end_seconds"]
            if total < compute:
                raise RuntimeError("Uncached compute time exceeds measured end-to-end time")
            axes[1].bar(
                task, compute, color=COLORS[0], label="Reported explanation compute" if i == 0 else None
            )
            axes[1].bar(
                task,
                total - compute,
                bottom=compute,
                color=COLORS[1],
                label="Queue/import/HTTP/poll overhead" if i == 0 else None,
            )
        axes[0].set(
            xlabel="Concurrent clients",
            ylabel="Distinct-case prediction HTTP p95 (ms)",
            xticks=[1, 4, 8],
            ylim=(0, None),
        )
        axes[0].legend(frameon=False)
        axes[1].set(
            ylabel="Uncached standard explanation time (s)", title="One end-to-end example per dataset"
        )
        axes[1].legend(frameon=False, fontsize=8)
        writer.save(
            "F14",
            fig,
            "Actual loopback HTTP in the isolated Linux deployment. Warm inference uses distinct previously unpredicted cases. The asynchronous explanation panel has n=1 per dataset and is not a p95 estimate. Raw cache-read timings, CPU/RAM metadata and all latency samples are retained.",
            data,
            [path],
        )
