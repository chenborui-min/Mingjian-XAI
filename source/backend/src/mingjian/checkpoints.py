"""Content-verified case checkpoints and one-writer experiment execution."""

import functools
import inspect
import json

from filelock import FileLock, Timeout

from mingjian.common import DomainError, atomic_json, digest, file_hash
from mingjian.config import settings


def checkpoint_case(path, identity, compute):
    metadata = path.with_suffix(path.suffix + ".checkpoint.json")
    if path.exists() and metadata.exists():
        check = json.loads(metadata.read_text(encoding="utf-8"))
        if check["identity"] != identity or check["sha256"] != file_hash(path):
            raise DomainError("checkpoint_integrity", "实验断点文件或配置指纹不一致", 409)
        return json.loads(path.read_text(encoding="utf-8"))
    result = compute()
    atomic_json(path, result)
    atomic_json(metadata, {"identity": identity, "sha256": file_hash(path)})
    return result


def single_study_writer(function):
    signature = inspect.signature(function)

    @functools.wraps(function)
    def execute(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        bound.apply_defaults()
        parameters = bound.arguments
        if parameters["profile"] != "research":
            return function(*args, **kwargs)
        identity = digest(
            {k: parameters[k] for k in ("study_id", "model_id", "suite", "seed", "budget_regime")}
        )
        folder = settings().root / ".runtime/locks"
        folder.mkdir(parents=True, exist_ok=True)
        try:
            with FileLock(folder / (identity + ".lock"), timeout=0):
                return function(*args, **kwargs)
        except Timeout:
            raise DomainError(
                "experiment_already_running", "同一冻结实验正在执行，请查看已有任务", 409
            ) from None

    return execute
