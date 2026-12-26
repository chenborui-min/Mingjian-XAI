"""Preregistration binds final access to a complete, hash-verified study."""

import json
import re

import joblib
import numpy as np
import yaml
from sqlalchemy import select

from mingjian.common import DomainError, atomic_json, digest, file_hash, now
from mingjian.config import settings
from mingjian.db import Dataset, Policy, transaction
from mingjian.models import get_model


def study_folder(study_id):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}", study_id):
        raise DomainError("invalid_study_id", "研究编号格式不合法", 422)
    return settings().root / "artifacts/studies" / study_id


def read_config(config_path="configs/confirmatory-study.yaml"):
    return yaml.safe_load((settings().root / config_path).read_text(encoding="utf-8"))


def select_families(config, models):
    selected, evidence = {}, {}
    for task in config["datasets"]:
        scores = {}
        for family in config["families"]:
            rows = [models[f"{task}/{family}/{seed}"] for seed in config["seeds"]]
            scores[family] = float(np.mean([m["selection_AP"] for m in rows]))
        best = max(scores.values())
        eligible = {
            family for family, score in scores.items() if best - score <= config["selection"]["tie_tolerance"]
        }
        selected[task] = next(f for f in config["selection"]["complexity_order"] if f in eligible)
        evidence[task] = {
            "selected_family": selected[task],
            "mean_D_tune_AP": scores,
            "rule": config["selection"],
        }
    return selected, evidence


def freeze_study(config_path="configs/confirmatory-study.yaml"):
    from mingjian.experiments import source_fingerprint

    config = read_config(config_path)
    folder = study_folder(config["study_id"])
    frozen_path = folder / "frozen-protocol.json"
    if frozen_path.exists():
        return load_frozen_study(config["study_id"])
    training = json.loads((folder / "training-state.json").read_text(encoding="utf-8"))
    development = json.loads((folder / "development-state.json").read_text(encoding="utf-8"))
    expected = {
        f"{task}/{family}/{seed}"
        for task in config["datasets"]
        for family in config["families"]
        for seed in config["seeds"]
    }
    if not expected.issubset(training["models"]):
        raise DomainError("study_training_incomplete", "研究模型矩阵尚未全部完成", 409)
    if development["source_hash"] != source_fingerprint():
        raise DomainError("development_source_changed", "开发验证后源码已变化，需要重新验证相关开发协议", 409)
    if development.get("config_digest") != digest(config):
        raise DomainError(
            "development_config_changed", "开发验证与研究配置不一致，请重新生成对应开发证据", 409
        )
    selected, selection = select_families(config, training["models"])
    model_records = {}
    policies = {}
    for key in sorted(expected):
        record = training["models"][key]
        model = get_model(record["id"])
        if model.checksum != record["checksum"] or file_hash(settings().root / model.path) != model.checksum:
            raise DomainError("study_model_integrity", "研究模型文件与登记指纹不一致", 409)
        for name, checksum in record["training_sources"].items():
            if file_hash(settings().root / "backend/src/mingjian" / name) != checksum:
                raise DomainError("training_source_changed", "训练实现已改变，需要重新登记训练矩阵", 409)
        model_records[key] = record
    with transaction() as session:
        datasets = {d.id: d for d in session.scalars(select(Dataset))}
        dataset_records = {}
        for task in config["datasets"]:
            sample = training["models"][f"{task}/{selected[task]}/{config['seeds'][0]}"]
            dataset = datasets[sample["dataset_id"]]
            if dataset.profile.get("test_unsealed"):
                raise DomainError("study_test_already_open", "此轮确认性研究要求尚未开放的最终测试", 409)
            dataset_records[task] = {"id": dataset.id, "checksum": dataset.checksum}
            dataset_records[task]["test_n"] = dataset.profile["partitions"]["D_test"]["count"]
            for seed in config["seeds"]:
                key = f"{task}/{selected[task]}/{seed}"
                policy_id = development["policies"].get(key)
                policy = session.get(Policy, policy_id) if policy_id else None
                if (
                    not policy
                    or not policy.manifest["full_development_validation"]
                    or policy.model_id != model_records[key]["id"]
                ):
                    raise DomainError(
                        "study_policy_incomplete", "每个确认性模型都需要完整 D_rank/D_gate 策略", 409
                    )
                path = settings().root / policy.path
                if file_hash(path) != policy.checksum or "sorters" not in joblib.load(path):
                    raise DomainError("study_policy_integrity", "冻结策略必须包含全部基线与消融排序器", 409)
                policies[key] = {"id": policy.id, "checksum": policy.checksum}
        required = {f"{task}/budgets" for task in config["datasets"]}
        if not required.issubset(development.get("pilots", {})):
            raise DomainError("study_pilot_incomplete", "两数据集的解释与搜索预算开发实验尚未完成", 409)
    protocol = {
        "schema": 1,
        "study_id": config["study_id"],
        "frozen_at": now(),
        "source_hash": source_fingerprint(),
        "config": config,
        "models": model_records,
        "datasets": dataset_records,
        "selection": selection,
        "selected_families": selected,
        "policies": policies,
        "metadata_scope": "Import-time dataset schema, covariate ranges and partition counts are visible; model preprocessing, explanation backgrounds, calibration and ranking fitting remain split-specific. Final individual outcome labels are sealed.",
        "development_evidence": development,
        "inference_rule": "within-seed paired cases/blocks; across-seed variation separately reported; no treating repeats as independent people",
    }
    atomic_json(frozen_path, protocol)
    atomic_json(
        folder / "frozen-protocol.sha256.json",
        {"sha256": file_hash(frozen_path), "content_digest": digest(protocol)},
    )
    return protocol


def load_frozen_study(study_id):
    from mingjian.experiments import source_fingerprint

    folder = study_folder(study_id)
    path = folder / "frozen-protocol.json"
    if not path.is_file():
        raise DomainError("study_not_frozen", "请先完成开发验证并冻结完整研究协议", 409)
    check = json.loads((folder / "frozen-protocol.sha256.json").read_text(encoding="utf-8"))
    if file_hash(path) != check["sha256"]:
        raise DomainError("study_protocol_integrity", "冻结协议文件校验失败", 409)
    protocol = json.loads(path.read_text(encoding="utf-8"))
    if protocol["source_hash"] != source_fingerprint():
        raise DomainError("study_source_changed", "源码与确认性研究冻结版本不一致", 409)
    return protocol
