import hashlib
import io
import math
import zipfile
from functools import lru_cache
from typing import Any

import httpx
import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split
from sqlalchemy import select

from mingjian.common import DomainError, atomic_bytes, atomic_json, digest, file_hash, plain
from mingjian.config import settings
from mingjian.db import Dataset, transaction

SPLITS = {
    "D_fit": 0.45,
    "D_tune": 0.10,
    "D_cal": 0.10,
    "D_threshold": 0.03,
    "D_rank": 0.075,
    "D_gate": 0.045,
    "D_test": 0.20,
}
CREDIT_LABELS = {
    "LIMIT_BAL": "信用额度",
    "SEX": "性别",
    "EDUCATION": "教育类别",
    "MARRIAGE": "婚姻类别",
    "AGE": "年龄",
    "PAY_0": "9月还款状态",
    "PAY_2": "8月还款状态",
    "PAY_3": "7月还款状态",
    "PAY_4": "6月还款状态",
    "PAY_5": "5月还款状态",
    "PAY_6": "4月还款状态",
    **{f"BILL_AMT{i}": f"{10 - i}月账单金额" for i in range(1, 7)},
    **{f"PAY_AMT{i}": f"{10 - i}月已还金额" for i in range(1, 7)},
}
BANK_LABELS = {
    "age": "年龄",
    "job": "职业",
    "marital": "婚姻类别",
    "education": "教育类别",
    "default": "已有违约记录",
    "housing": "住房贷款",
    "loan": "个人贷款",
    "contact": "联络方式",
    "month": "联络月份",
    "day_of_week": "联络星期",
    "duration": "当次通话时长（排除）",
    "campaign": "本次活动接触次数",
    "pdays": "距上次活动天数",
    "previous": "此前接触次数",
    "poutcome": "上次活动结果",
    "emp.var.rate": "就业变化率",
    "cons.price.idx": "消费者价格指数",
    "cons.conf.idx": "消费者信心指数",
    "euribor3m": "三个月利率",
    "nr.employed": "就业人数指标",
}
SOURCES = {
    "credit": {
        "name": "信用卡客户违约",
        "positive_label": "下期违约",
        "negative_label": "下期未违约",
        "url": "https://archive.ics.uci.edu/static/public/350/default+of+credit+card+clients.zip",
        "citation": "https://doi.org/10.24432/C55S3H",
        "license": "CC BY 4.0",
        "period": "2005年4—9月历史记录",
        "expected_rows": 30000,
    },
    "bank": {
        "name": "银行营销订阅 · 独立基准",
        "positive_label": "订阅",
        "negative_label": "未订阅",
        "url": "https://archive.ics.uci.edu/static/public/222/bank+marketing.zip",
        "citation": "https://doi.org/10.24432/C5K306",
        "license": "CC BY 4.0",
        "period": "2008—2010年，按官方行顺序留出",
        "expected_rows": 41188,
    },
}


def field_schema(frame: pd.DataFrame, task: str) -> tuple[list[dict], list[str]]:
    labels = CREDIT_LABELS if task == "credit" else BANK_LABELS
    excluded = (
        {"SEX", "EDUCATION", "MARRIAGE", "AGE"}
        if task == "credit"
        else {
            "duration",
            "age",
            "marital",
            "education",
        }
    )
    fields = []
    for key in frame.columns:
        if key in {"target", "row_id", "split"}:
            continue
        cat = (
            (task == "credit" and key in {"SEX", "EDUCATION", "MARRIAGE"})
            or (task == "credit" and key.startswith("PAY_") and not key.startswith("PAY_AMT"))
            or pd.api.types.is_object_dtype(frame[key])
            or isinstance(frame[key].dtype, pd.CategoricalDtype)
        )
        item: dict[str, Any] = {
            "key": key,
            "label": labels.get(key, key),
            "type": "category" if cat else "number",
            "in_model": key not in excluded,
            "locked": key in excluded,
            "unit": "NT$" if task == "credit" and ("AMT" in key or key == "LIMIT_BAL") else "",
            "actionable": False,
        }
        if cat:
            item["values"] = plain(sorted(frame[key].dropna().unique().tolist(), key=str))
        else:
            numeric = pd.to_numeric(frame[key], errors="raise")
            item.update(
                plain(
                    {
                        "min": numeric.min(),
                        "max": numeric.max(),
                        "median": numeric.median(),
                        "q05": numeric.quantile(0.05),
                        "q95": numeric.quantile(0.95),
                    }
                )
            )
            item["integer"] = bool(np.allclose(numeric % 1, 0))
        item["meaning"] = "历史条件对照可修改" if key not in excluded else "模型排除；保留用于审计"
        if key == "duration":
            item["meaning"] = "当次联络结束后才可获得，联络前预测排除"
        if key.startswith("PAY_") and not key.startswith("PAY_AMT"):
            item["meaning"] = "历史状态编码；-2、0单独保留，不擅自赋予逾期语义"
        fields.append(item)
    return fields, [f["key"] for f in fields if f["in_model"]]


def split_frame(frame: pd.DataFrame, task: str, seed: int = 17) -> tuple[pd.Series, dict]:
    raw_features = frame.drop(columns=["row_id", "target", "split"], errors="ignore")
    group_hash = pd.util.hash_pandas_object(raw_features, index=False).astype(str)
    result = pd.Series("", index=frame.index, dtype="string")
    if task == "bank":
        # Boundaries preserve the official order. Exact duplicate groups crossing a
        # boundary are placed in a separate audit set, never reused for training.
        start = 0
        for name, fraction in SPLITS.items():
            end = len(frame) if name == "D_test" else start + round(fraction * len(frame))
            result.iloc[start:end] = name
            start = end
        group_splits = pd.DataFrame({"g": group_hash, "s": result}).groupby("g")["s"].nunique()
        crossing = set(group_splits[group_splits > 1].index)
        result.loc[group_hash.isin(crossing)] = "audit_duplicate"
    else:
        group_y = frame.groupby(group_hash)["target"].mean().ge(0.5).astype(int)
        remaining = group_y.index.to_numpy()
        for name, fraction in SPLITS.items():
            if name == "D_test":
                selected = remaining
            else:
                rest_fraction = sum(
                    v for k, v in SPLITS.items() if list(SPLITS).index(k) >= list(SPLITS).index(name)
                )
                selected, remaining = train_test_split(
                    remaining,
                    train_size=fraction / rest_fraction,
                    stratify=group_y.loc[remaining],
                    random_state=seed,
                )
            result.loc[group_hash.isin(selected)] = name
    audit = {
        "group_count": int(group_hash.nunique()),
        "duplicate_rows": int(group_hash.duplicated().sum()),
        "conflicting_label_groups": int(frame.groupby(group_hash)["target"].nunique().gt(1).sum()),
        "customer_isolation": "exact-feature duplicate groups; no inferred identity",
        "strategy": "official_order_blocks" if task == "bank" else "stratified_duplicate_groups",
    }
    return result, audit


def register_frame(frame: pd.DataFrame, task: str, provenance: dict, key: str | None = None) -> Dataset:
    frame = frame.copy().reset_index(drop=True)
    if frame["target"].isna().any() or not set(frame["target"].unique()).issubset({0, 1}):
        raise DomainError("invalid_target", "目标列必须完整且为0/1")
    if frame["target"].nunique() != 2 or frame["target"].value_counts().min() < 30 or len(frame) < 300:
        raise DomainError("insufficient_data", "训练数据至少300行，每类至少30行")
    if "row_id" not in frame:
        frame.insert(0, "row_id", np.arange(1, len(frame) + 1))
    if not frame["row_id"].is_unique:
        raise DomainError("duplicate_id", "记录编号必须唯一")
    fields, features = field_schema(frame, task)
    raw_signature = digest(
        {
            "data": pd.util.hash_pandas_object(frame, index=False).astype(str).tolist(),
            "schema_version": 2,
            "split": SPLITS,
            "seed": 17,
            "task": task,
        }
    )
    dataset_key = key or f"{task}-{raw_signature[:12]}"
    with transaction() as session:
        existing = session.scalar(select(Dataset).where(Dataset.key == dataset_key))
        if existing:
            return existing
    frame["split"], audit = split_frame(frame, task)
    relative = f"data/processed/{dataset_key}.parquet"
    path = settings().root / relative
    buffer = io.BytesIO()
    frame.to_parquet(buffer, index=False)
    atomic_bytes(path, buffer.getvalue())
    partitions = {
        str(k): {"count": int(len(g)), "positive": int(g.target.sum()), "ids_hash": digest(g.row_id.tolist())}
        for k, g in frame.groupby("split")
    }
    task_metadata = SOURCES.get(task, {})
    # Official citations, dates and licenses describe the downloaded dataset,
    # not arbitrary files that merely use the same field schema.
    source_metadata = (
        task_metadata
        if provenance.get("source") == "UCI official"
        else {
            "name": "自定义数据",
            "positive_label": task_metadata.get("positive_label", "正类"),
            "negative_label": task_metadata.get("negative_label", "负类"),
            "source": "user provided",
            "license": "用户提供，未核验",
            "citation": "",
            "url": "",
            "period": "未提供记录时期",
            "synthetic": None,
        }
    )
    profile = {
        **source_metadata,
        **provenance,
        "task": task,
        "rows": len(frame),
        "features": features,
        "fields": fields,
        "partitions": partitions,
        "audit": audit,
        "positive": int(frame.target.sum()),
        "positive_rate": float(frame.target.mean()),
        "missing_cells": int(frame.isna().sum().sum()),
        "processed_sha256": file_hash(path),
        "split_manifest": {str(k): plain(g.row_id.tolist()) for k, g in frame.groupby("split")},
        "test_unsealed": False,
    }
    atomic_json(path.with_suffix(".manifest.json"), {"version": 2, "signature": raw_signature, **profile})
    with transaction() as session:
        row = Dataset(
            key=dataset_key,
            task=task,
            name=profile["name"],
            path=relative,
            checksum=raw_signature,
            profile=plain(profile),
        )
        session.add(row)
        session.flush()
        return row


def download_dataset(task: str) -> Dataset:
    if task not in SOURCES:
        raise DomainError("unknown_dataset", "不支持的数据任务")
    raw_path = settings().root / f"data/raw/{task}.zip"
    if not raw_path.exists():
        with httpx.Client(timeout=90, follow_redirects=True) as client:
            response = client.get(SOURCES[task]["url"])
            response.raise_for_status()
            if len(response.content) > 30 * 1024 * 1024:
                raise DomainError("source_too_large", "数据源超出允许大小")
            atomic_bytes(raw_path, response.content)
    with zipfile.ZipFile(raw_path) as archive:
        if task == "credit":
            name = next(n for n in archive.namelist() if n.lower().endswith(".xls"))
            frame = pd.read_excel(io.BytesIO(archive.read(name)), header=1, engine="xlrd")
            frame = frame.rename(columns={"ID": "row_id", "default payment next month": "target"})
            frame.columns = [str(c).strip() for c in frame.columns]
        else:
            nested = next((n for n in archive.namelist() if n.endswith("bank-additional.zip")), None)
            data_archive = zipfile.ZipFile(io.BytesIO(archive.read(nested))) if nested else archive
            name = next(n for n in data_archive.namelist() if n.endswith("bank-additional-full.csv"))
            frame = pd.read_csv(io.BytesIO(data_archive.read(name)), sep=";")
            frame["target"] = frame.pop("y").map({"yes": 1, "no": 0})
    if len(frame) != SOURCES[task]["expected_rows"]:
        raise DomainError("source_mismatch", "官方数据规模与预期不符，请检查来源版本")
    return register_frame(
        frame,
        task,
        {
            "source_sha256": file_hash(raw_path),
            "source": "UCI official",
            "synthetic": False,
            "purpose": "development_and_sealed_evaluation",
        },
    )


def get_dataset(dataset_id: str) -> Dataset:
    with transaction() as session:
        result = session.get(Dataset, dataset_id)
        if not result:
            raise DomainError("dataset_not_found", "数据版本不存在", 404)
        return result


@lru_cache(maxsize=8)
def _load(path: str, checksum: str, mtime_ns: int) -> pd.DataFrame:
    full = (settings().root / path).resolve()
    if not full.is_relative_to(settings().root) or file_hash(full) != checksum:
        raise DomainError("dataset_integrity", "数据产物完整性校验失败", 409)
    return pd.read_parquet(full)


def load_frame(dataset: Dataset) -> pd.DataFrame:
    return _load(
        dataset.path, dataset.profile["processed_sha256"], (settings().root / dataset.path).stat().st_mtime_ns
    ).copy(deep=True)


def validate_input(dataset: Dataset, values: dict) -> dict:
    fields = dataset.profile["fields"]
    known = {f["key"] for f in fields}
    errors = []
    output = {}
    for extra in set(values) - known:
        errors.append({"field": extra, "reason": "未知字段"})
    for field in fields:
        key = field["key"]
        value = values.get(key)
        if value is None or isinstance(value, bool):
            errors.append({"field": key, "reason": "必填字段，不能使用布尔值"})
            continue
        if field["type"] == "category":
            if value not in field["values"]:
                errors.append({"field": key, "reason": "类别不在该数据版本字典中"})
            else:
                output[key] = value
        else:
            try:
                if isinstance(value, (list, dict)):
                    raise ValueError
                number = float(value)
                if not math.isfinite(number) or abs(number) > 1e12:
                    raise ValueError
                if field.get("integer") and number != int(number):
                    raise ValueError
                if (key == "LIMIT_BAL" and number <= 0) or (key == "AGE" and not 18 <= number <= 120):
                    raise ValueError
                output[key] = int(number) if field.get("integer") else number
            except (ValueError, TypeError, OverflowError):
                errors.append({"field": key, "reason": "数值类型、有限性或业务范围不合法"})
    if errors:
        raise DomainError("input_validation", "请检查输入字段", 422, errors)
    return output


def import_csv(content: bytes, task: str = "credit") -> Dataset:
    try:
        frame = pd.read_csv(io.BytesIO(content), encoding="utf-8-sig")
        if task == "credit":
            required = set(CREDIT_LABELS) | {"target"}
            if not required.issubset(frame.columns):
                raise DomainError(
                    "missing_columns",
                    "CSV必须包含全部业务字段和target标签",
                    422,
                    {"missing": sorted(required - set(frame.columns))},
                )
            frame = frame[[*(c for c in CREDIT_LABELS), "target"]]
        else:
            raise DomainError("import_task", "首版自定义导入使用信用卡标准字段")
        if len(frame) > 100_000 or frame.isna().any().any():
            raise DomainError("invalid_rows", "数据不能超过100000行，且不允许缺失值", 422)
        for field in CREDIT_LABELS:
            frame[field] = pd.to_numeric(frame[field], errors="raise")
        if not np.isfinite(frame.to_numpy(dtype=float)).all():
            raise DomainError("nonfinite_data", "导入数据含非有限数值", 422)
        if (frame.LIMIT_BAL <= 0).any() or not frame.AGE.between(18, 120).all():
            raise DomainError("invalid_rows", "信用额度或年龄不合法", 422)
        if not np.equal(frame[CREDIT_LABELS.keys()].to_numpy() % 1, 0).all():
            raise DomainError("invalid_rows", "标准信用记录各业务字段必须是整数", 422)
        for key, allowed in {"SEX": [1, 2], "EDUCATION": range(7), "MARRIAGE": range(4)}.items():
            if not frame[key].isin(allowed).all():
                raise DomainError("invalid_category", f"{key} 含未知类别", 422)
        for key in [k for k in CREDIT_LABELS if k.startswith("PAY_") and not k.startswith("PAY_AMT")]:
            if not frame[key].isin(range(-2, 10)).all():
                raise DomainError("invalid_category", f"{key} 含未知状态类别", 422)
        return register_frame(
            frame,
            task,
            {
                "source": "user CSV",
                "name": "自定义信用记录",
                "synthetic": None,
                "source_sha256": hashlib.sha256(content).hexdigest(),
            },
        )
    except DomainError:
        raise
    except (ValueError, UnicodeError, pd.errors.ParserError) as error:
        raise DomainError("invalid_csv", "CSV编码或数值格式不正确", 422) from error


def public_profile(dataset: Dataset) -> dict:
    return {
        "id": dataset.id,
        "key": dataset.key,
        "name": dataset.name,
        "task": dataset.task,
        "checksum": dataset.checksum,
        "created_at": dataset.created_at,
        **{k: v for k, v in dataset.profile.items() if k != "split_manifest"},
    }
