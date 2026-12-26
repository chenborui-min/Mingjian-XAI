"""Compare registered model predictions across independent platform installs."""

import argparse
import json
import platform
from importlib.metadata import version
from pathlib import Path

import numpy as np
import torch
from mingjian.common import atomic_json, file_hash, now
from mingjian.db import Model, transaction
from mingjian.experiments import source_fingerprint
from mingjian.models import load_bundle, validate_model
from sqlalchemy import select
from threadpoolctl import threadpool_limits


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["reference", "verify"])
    parser.add_argument("reference", type=Path)
    parser.add_argument("--output", type=Path, default=Path(".runtime/verification/model-portability.json"))
    args = parser.parse_args()
    torch.set_num_threads(4)
    limits = threadpool_limits(4)
    with transaction() as session:
        models = session.scalars(select(Model).order_by(Model.id)).all()
    rows = []
    expected = json.loads(args.reference.read_text(encoding="utf-8")) if args.action == "verify" else None
    if expected and expected["source_hash"] != source_fingerprint():
        raise RuntimeError("Cross-platform comparison must use identical backend source")
    expected_models = {r["model_id"]: r for r in expected["models"]} if expected else {}
    if expected and set(expected_models) != {m.id for m in models}:
        raise RuntimeError("Cross-platform model registry differs")
    for model in models:
        bundle = load_bundle(model)
        frame = bundle.reference.iloc[:32]
        probability = bundle.probability(frame)
        base_dtype = bundle.base_probability(frame).dtype
        checks = validate_model(model)
        row = {
            "model_id": model.id,
            "family": model.family,
            "checksum": model.checksum,
            "n": len(frame),
            "probability_dtype": str(probability.dtype),
            "base_probability_dtype": str(base_dtype),
            "checks": checks,
        }
        if expected:
            source = expected_models[model.id]
            if source["checksum"] != model.checksum:
                raise RuntimeError("Model byte checksum changed between platforms")
            error = float(np.max(np.abs(probability - np.asarray(source["probability"]))))
            # The complete pipeline can use float32 in classical estimators too.
            # Derive the numeric floor from its actual output dtypes, not its name.
            uses_float32 = probability.dtype.itemsize <= 4 or base_dtype.itemsize <= 4
            tolerance = (
                5e-6
                if model.family in {"tabnet", "ft_transformer"}
                else 4 * np.finfo(np.float32).eps
                if uses_float32
                else 1e-8
            )
            disagreements = int(
                np.count_nonzero(
                    (probability >= bundle.threshold)
                    != (np.asarray(source["probability"]) >= bundle.threshold)
                )
            )
            row.update(
                max_absolute_error=error,
                tolerance=float(tolerance),
                decision_disagreements=disagreements,
                passed=bool(error <= tolerance and disagreements == 0),
            )
        else:
            row["probability"] = probability.tolist()
        rows.append(row)
        print(model.family, model.id, "PASS" if row.get("passed", True) else "FAIL", flush=True)
    report = {
        "at": now(),
        "source_hash": source_fingerprint(),
        "platform": platform.platform(),
        "versions": {
            name: version(name) for name in ("numpy", "scikit-learn", "torch", "xgboost", "interpret-core")
        },
        "inference_device": "cpu",
        "threads": 4,
        "reference_sha256": file_hash(args.reference) if expected else None,
        "models": rows,
        "passed": all(row.get("passed", True) for row in rows),
        "tolerance_policy": "float64 pipeline 1e-8; float32 base or calibrated probabilities four epsilons; neural 5e-6; no threshold decision disagreements",
        "uses_final_test": False,
    }
    atomic_json(args.output if expected else args.reference, report)
    if not report["passed"]:
        raise RuntimeError(
            "Cross-platform differences exceeded the documented numeric/decision limits; all observations saved"
        )
    del limits
    print("Verified registered model packages:", len(rows), flush=True)


if __name__ == "__main__":
    main()
