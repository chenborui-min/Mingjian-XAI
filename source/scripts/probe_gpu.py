"""Real short GPU fits and CPU serialization roundtrip, without opening final data."""

import os
import time

os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")

import joblib
import numpy as np
import torch
from mingjian.common import atomic_json, file_hash, now
from mingjian.compute import execution_environment, training_device
from mingjian.config import settings
from mingjian.models import fit_estimator


def main():
    if not torch.cuda.is_available():
        raise RuntimeError("GPU probe requires an actual available CUDA device")
    settings().training_device = "cuda"
    folder = settings().root / ".runtime/verification/gpu"
    folder.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(17)
    x = rng.normal(size=(1024, 6)).astype(np.float32)
    y = (x[:, 0] + 0.25 * x[:, 1] > 0).astype(int)
    groups = {str(i): [i] for i in range(6)}
    report = {"at": now(), "synthetic_fixture": True, "checks": []}
    for family, config in [
        ("xgboost", {"max_depth": 3, "n_estimators": 15}),
        ("tabnet", {"n_steps": 3, "n_d": 8, "epochs": 2}),
        ("ft_transformer", {"width": 8, "epochs": 2}),
    ]:
        torch.cuda.reset_peak_memory_stats()
        start = time.perf_counter()
        model = fit_estimator(family, config, x, y, groups, 17, "development")
        expected = model.predict_proba(x[:32])
        path = folder / f"{family}.joblib"
        joblib.dump(model, path, compress=3)
        restored = joblib.load(path)
        actual = restored.predict_proba(x[:32])
        np.testing.assert_allclose(expected, actual, atol=1e-7)
        assert np.isfinite(actual).all() and np.allclose(actual.sum(axis=1), 1)
        network = getattr(restored, "network", getattr(restored, "model", None))
        if network is not None:
            assert next(network.parameters()).device.type == "cpu"
        device = training_device(family)
        if device == "cuda":
            assert torch.cuda.max_memory_allocated(0) > 0
        report["checks"].append(
            {
                "family": family,
                "seconds": time.perf_counter() - start,
                "max_roundtrip_error": float(np.max(np.abs(actual - expected))),
                "artifact_sha256": file_hash(path),
                "execution": execution_environment(device),
            }
        )
        atomic_json(folder / "gpu-verification.json", report)
        print(f"{family}: {device} fit and CPU package roundtrip passed", flush=True)
    report["passed"] = True
    atomic_json(folder / "gpu-verification.json", report)


if __name__ == "__main__":
    main()
