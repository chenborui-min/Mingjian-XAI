"""Read-only reproduction of a frozen attention diagnostic's failing case."""

import argparse
import json
import os
from datetime import UTC, datetime
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mkl-cbwr", choices=("COMPATIBLE", "AVX2,STRICT"))
    parser.add_argument("--disable-mkldnn", action="store_true")
    args = parser.parse_args()
    for name in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[name] = "4"
    if args.mkl_cbwr:
        os.environ["MKL_CBWR"] = args.mkl_cbwr
    import numpy as np
    import torch
    from mingjian.common import DomainError, atomic_json
    from mingjian.data import get_dataset, load_frame
    from mingjian.experiments import frame_values, source_fingerprint
    from mingjian.explain import RawAdapter, native_explanation, probability_shap
    from mingjian.models import get_model, load_bundle
    from threadpoolctl import threadpool_limits

    root = Path(__file__).resolve().parents[1]
    torch.set_num_threads(4)
    if args.disable_mkldnn:
        torch.backends.mkldnn.enabled = False
    limits = threadpool_limits(4)
    frozen = json.loads((root / "artifacts/studies/mingjian-2026-v1/frozen-protocol.json").read_text())
    assert source_fingerprint() == frozen["source_hash"]
    model = get_model(frozen["models"]["bank/tabnet/43"]["id"])
    bundle = load_bundle(model)
    dataset = get_dataset(model.dataset_id)
    frame = load_frame(dataset)
    sample = frame[frame.split == "D_test"].sample(1000, random_state=43)
    row_id = int(sample.iloc[350].row_id)
    values = frame_values(sample.iloc[[350]], dataset)[0]
    adapter = RawAdapter(bundle)
    matrix = adapter.encode(bundle.as_frame(values))
    original = float(bundle.probability(bundle.as_frame(values))[0])
    decoded = float(adapter.probability(matrix)[0])
    results = []
    for attempt in range(3):
        native_explanation(bundle, values)
        try:
            result = probability_shap(bundle, values, 43, permutations=4)
            results.append({"attempt": attempt, "passed": True, "residual": result["additivity_residual"]})
        except DomainError as error:
            results.append(
                {"attempt": attempt, "passed": False, "code": error.code, "details": error.details}
            )
    probabilities = {}
    for batch in (1, 2, 8, 32, 64, 256, 1024):
        probability = adapter.probability(np.repeat(matrix, batch, axis=0))
        probabilities[str(batch)] = {
            "first": float(probability[0]),
            "min": float(probability.min()),
            "max": float(probability.max()),
            "max_difference_from_single": float(np.abs(probability - original).max()),
        }
    report = {
        "at": datetime.now(UTC).isoformat(),
        "source_hash": source_fingerprint(),
        "kind": "read_only_failure_diagnostic_not_formal_result",
        "dataset": "bank",
        "seed": 43,
        "model_id": model.id,
        "sample_index": 350,
        "row_id": row_id,
        "test_labels_examined": False,
        "threads": 4,
        "original_probability": original,
        "adapter_single_probability": decoded,
        "shap_repeated_calls": results,
        "batch_probabilities": probabilities,
        "torch_version": torch.__version__,
        "mkl_cbwr": os.environ.get("MKL_CBWR"),
        "mkldnn_enabled": torch.backends.mkldnn.enabled,
        "calibration_slope": float(bundle.calibrator.coef_[0, 0]),
        "original_base_probability": float(bundle.base_probability(bundle.as_frame(values))[0]),
    }
    variant = (args.mkl_cbwr or "default").lower().replace(",", "-")
    if args.disable_mkldnn:
        variant += "-without-mkldnn"
    atomic_json(root / f".runtime/verification/attention-additivity-{variant}.json", report)
    print(json.dumps(report, ensure_ascii=True, indent=2))
    del limits


if __name__ == "__main__":
    main()
