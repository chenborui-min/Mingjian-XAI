"""Explicit training device selection; released predictors remain CPU portable."""

import os
import platform
from importlib.metadata import version

from mingjian.common import DomainError
from mingjian.config import settings


def training_device(family):
    requested = settings().training_device
    if requested not in {"auto", "cpu", "cuda"}:
        raise DomainError("invalid_device", "训练设备应为 auto、cpu 或 cuda", 422)
    # The locked Windows XGBoost wheel uses CUDA 13.3, beyond the available
    # driver. Its small tabular workload uses explicit CPU hist training.
    if family not in {"tabnet", "ft_transformer"} or requested == "cpu":
        return "cpu"
    os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
    import torch

    available = torch.cuda.is_available()
    if requested == "cuda" and not available:
        raise DomainError("cuda_unavailable", "已要求 CUDA，但当前 PyTorch 或显卡不可用", 409)
    return "cuda" if available else "cpu"


def execution_environment(device):
    result = {
        "training_device": device,
        "inference_device": "cpu",
        "python": platform.python_version(),
        "platform": platform.platform(),
        "packages": {p: version(p) for p in ("torch", "xgboost", "scikit-learn", "numpy")},
        "cpu_threads": 4,
    }
    if device == "cuda":
        import torch

        result.update(
            cuda_runtime=torch.version.cuda,
            gpu=torch.cuda.get_device_name(0),
            gpu_memory_bytes=torch.cuda.get_device_properties(0).total_memory,
            peak_allocated_bytes=torch.cuda.max_memory_allocated(0),
            deterministic_algorithms=True,
        )
    return result
