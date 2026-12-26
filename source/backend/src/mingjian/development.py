"""Real development-only budget curves and complete review policy preparation."""

import json
import time

import numpy as np
import pandas as pd
from sqlalchemy import select

from mingjian.common import atomic_json, digest, file_hash, now
from mingjian.counterfactual import search
from mingjian.data import get_dataset, load_frame
from mingjian.db import Policy, transaction
from mingjian.experiments import frame_values, run_suite, source_fingerprint
from mingjian.explain import lime_explanation, probability_shap
from mingjian.models import get_model, load_bundle
from mingjian.study import read_config, select_families, study_folder
from mingjian.version_audit import freeze_audit_versions

VARIANTS = [
    ("C0_nearest", "nearest", False, False),
    ("C1_dice_random", "dice_random", False, False),
    ("C2_dice_genetic", "dice_genetic", False, False),
    ("C3_beam", "beam", False, False),
    ("C4_support", "beam", False, True),
    ("C5_full", "beam", True, True),
]


def run_budget_pilot(model, config, folder, progress=None):
    dataset = get_dataset(model.dataset_id)
    frame = load_frame(dataset).query("split == 'D_tune'")
    bundle = load_bundle(model)
    seed = config["seeds"][0]
    task_folder = folder / "development" / dataset.task / model.id / source_fingerprint()[:16]
    task_folder.mkdir(parents=True, exist_ok=True)
    selected = frame.sample(min(config["development"]["explanation_cases"], len(frame)), random_state=seed)
    rows = []
    for row_id, values in zip(selected.row_id, frame_values(selected, dataset), strict=True):
        for permutations in config["development"]["explanation_permutations"]:
            start = time.monotonic()
            evidence = [probability_shap(bundle, values, seed + repeat, permutations) for repeat in range(3)]
            vectors = np.array([[r["contribution"] for r in e["contributions"]] for e in evidence])
            top = [set(np.argsort(abs(vector))[-5:]) for vector in vectors]
            local = lime_explanation(bundle, values, seed, samples=1000)
            rows.append(
                {
                    "row_id": int(row_id),
                    "permutations": permutations,
                    "repeats": 3,
                    "top5_jaccard": float(
                        np.mean([len(top[0] & other) / len(top[0] | other) for other in top[1:]])
                    ),
                    "contribution_std": float(vectors.std(axis=0).mean()),
                    "lime_mae": local["independent_weighted_mae"],
                    "seconds": time.monotonic() - start,
                    "max_additivity_residual": max(e["additivity_residual"] for e in evidence),
                }
            )
            if progress:
                progress(
                    len(rows),
                    len(selected) * len(config["development"]["explanation_permutations"]),
                    "开发解释预算曲线",
                )
    pd.DataFrame(rows).to_parquet(task_folder / "explanation_budget_curve.parquet", index=False)
    probability = bundle.probability(frame[bundle.features])
    eligible = frame.loc[probability >= bundle.threshold]
    selected = eligible.sample(min(config["development"]["budget_cases"], len(eligible)), random_state=seed)
    versions = freeze_audit_versions(model)
    attempts = []
    total = len(selected) * len(config["development"]["generation_budgets"]) * len(VARIANTS)
    for row_id, values in zip(selected.row_id, frame_values(selected, dataset), strict=True):
        for budget in config["development"]["generation_budgets"]:
            for name, method, robust, support in VARIANTS:
                key = f"{int(row_id)}-{budget}-{name}"
                artifact = task_folder / "counterfactual_cases" / (key + ".json")
                try:
                    if artifact.exists():
                        output = json.loads(artifact.read_text(encoding="utf-8"))
                    else:
                        output = search(
                            bundle,
                            values,
                            seed=seed,
                            method=method,
                            robust=robust,
                            support=support,
                            budget=budget,
                            seconds=30,
                            count=3,
                            audit_models=versions,
                        )
                        atomic_json(artifact, output)
                    candidate = output["candidates"][0] if output["candidates"] else None
                    attempts.append(
                        {
                            "row_id": int(row_id),
                            "method": name,
                            "budget": budget,
                            "success": candidate is not None,
                            "status": output["status"],
                            "distance": candidate["distance"] if candidate else None,
                            "input_validity": candidate["input_stress_validity"] if candidate else None,
                            "version_validity": candidate["model_update_validity"] if candidate else None,
                            "calls": output["generation_calls"],
                            "audit_calls": output["audit_calls"],
                            "seconds": output["seconds"],
                            "generation_seconds": output.get("generation_seconds"),
                            "artifact_sha256": file_hash(artifact),
                        }
                    )
                except Exception as error:
                    attempts.append(
                        {
                            "row_id": int(row_id),
                            "method": name,
                            "budget": budget,
                            "success": False,
                            "status": "error",
                            "error": type(error).__name__,
                            "error_message": str(error)[:300],
                        }
                    )
                    atomic_json(task_folder / "counterfactual_cases" / (key + ".failure.json"), attempts[-1])
                pd.DataFrame(attempts).to_parquet(
                    task_folder / "counterfactual_budget_curve.parquet", index=False
                )
                if progress:
                    progress(len(attempts), total, "开发反事实预算与消融")
    summary = {
        "model_id": model.id,
        "source_hash": source_fingerprint(),
        "split": "D_tune",
        "test_access": False,
        "explanation_rows": len(rows),
        "counterfactual_attempts": len(attempts),
        "eligible": len(eligible),
        "sampled": len(selected),
        "frozen_budget_choice": {
            "explanation_permutations": config["explanation"]["permutations"],
            "counterfactual": config["counterfactual"],
        },
        "selection_note": "full-budget preset is retained; curves disclose tradeoffs and whether saturation was reached, no search for test benefit",
        "at": now(),
    }
    atomic_json(task_folder / "budget-summary.json", summary)
    return {
        "path": task_folder.relative_to(settings_root()).as_posix(),
        "summary_sha256": file_hash(task_folder / "budget-summary.json"),
        "summary": summary,
    }


def settings_root():
    from mingjian.config import settings

    return settings().root


def develop_study(config_path="configs/confirmatory-study.yaml", tasks=None, progress=None):
    config = read_config(config_path)
    folder = study_folder(config["study_id"])
    training = json.loads((folder / "training-state.json").read_text(encoding="utf-8"))
    selection_config = {**config, "datasets": tasks or config["datasets"]}
    selected, evidence = select_families(selection_config, training["models"])
    path = folder / "development-state.json"
    state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"policies": {}, "pilots": {}}
    current_hash = source_fingerprint()
    if state.get("source_hash") != current_hash or state.get("config_digest") != digest(config):
        state = {"policies": {}, "pilots": {}, "supersedes": state.get("updated_at")}
    state.update(
        source_hash=current_hash,
        config_digest=digest(config),
        selection={**state.get("selection", {}), **evidence},
    )
    for task in tasks or config["datasets"]:
        for seed in config["seeds"]:
            key = f"{task}/{selected[task]}/{seed}"
            if key not in state["policies"]:
                output = run_suite(
                    training["models"][key]["id"],
                    suite="review",
                    profile="development",
                    limit=10000,
                    seed=seed,
                    progress=progress,
                )
                with transaction() as session:
                    policy = session.scalar(
                        select(Policy).where(Policy.experiment_id == output["experiment_id"])
                    )
                if not policy.manifest["full_development_validation"]:
                    raise RuntimeError("Partial development policy is not acceptable for study freeze")
                state["policies"][key] = policy.id
                state["updated_at"] = now()
                atomic_json(path, state)
        key = task + "/budgets"
        if key not in state["pilots"]:
            model_key = f"{task}/{selected[task]}/{config['seeds'][0]}"
            state["pilots"][key] = run_budget_pilot(
                get_model(training["models"][model_key]["id"]), config, folder, progress
            )
            state["updated_at"] = now()
            atomic_json(path, state)
    return state
