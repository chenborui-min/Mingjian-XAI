"""Locate rejected CSV cells without changing the authoritative import rules."""

import csv
import hashlib
import io
import math
import re
from collections import Counter

from mingjian.common import DomainError, atomic_bytes, file_hash
from mingjian.config import settings
from mingjian.data import CREDIT_LABELS


def archive_csv(content):
    checksum = hashlib.sha256(content).hexdigest()
    path = settings().root / "data/raw/uploads" / (checksum + ".csv")
    if path.exists():
        if file_hash(path) != checksum:
            raise DomainError("raw_source_integrity", "已保存的原始CSV完整性校验失败", 409)
    else:
        atomic_bytes(path, content)
    return checksum


def rejected_csv_details(content, original, limit=100):
    rows, total, records = [], 0, 0
    contract_violation = False
    numeric = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")

    def issue(line, record, field, reason):
        nonlocal total
        total += 1
        if len(rows) < limit:
            rows.append({"line": line, "record": record, "field": field, "reason": reason})

    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        issue(content[: error.start].count(b"\n") + 1, None, "文件编码", "不是合法 UTF-8 编码")
    else:
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        try:
            headers = next(reader, [])
            duplicates = sorted(key for key, count in Counter(headers).items() if count > 1)
            if duplicates:
                issue(1, None, "表头", "字段名重复：" + ", ".join(duplicates))
                contract_violation = True
            missing = sorted((set(CREDIT_LABELS) | {"target"}) - set(headers))
            if missing:
                issue(1, None, "表头", "缺少字段：" + ", ".join(missing))
            allowed = {"SEX": {1, 2}, "EDUCATION": set(range(7)), "MARRIAGE": set(range(4))}
            for record in reader:
                if not record:
                    continue
                records += 1
                if len(record) != len(headers):
                    issue(
                        reader.line_num, records, "记录结构", f"应有 {len(headers)} 列，实际 {len(record)} 列"
                    )
                    contract_violation = True
                    continue
                for field, value in zip(headers, record, strict=True):
                    if field not in CREDIT_LABELS and field != "target":
                        continue
                    if not value.strip():
                        issue(reader.line_num, records, field, "必填字段为空")
                        continue
                    try:
                        if not numeric.fullmatch(value.strip()) and value.strip().lower() not in {
                            "nan",
                            "inf",
                            "infinity",
                            "+inf",
                            "-inf",
                        }:
                            raise ValueError
                        number = float(value)
                    except ValueError:
                        issue(reader.line_num, records, field, "不是合法数值")
                        continue
                    reason = None
                    if not math.isfinite(number):
                        reason = "数值必须有限"
                    elif abs(number) > 1e12:
                        reason = "数值超出案例输入支持的 ±1e12 范围"
                        contract_violation = True
                    elif field == "target" and number not in {0, 1}:
                        reason = "目标标签必须为 0 或 1"
                    elif field != "target" and number != int(number):
                        reason = "标准信用记录业务字段必须是整数"
                    elif field in allowed and number not in allowed[field]:
                        reason = "类别不在标准字典中"
                    elif (
                        field.startswith("PAY_")
                        and not field.startswith("PAY_AMT")
                        and number not in range(-2, 10)
                    ):
                        reason = "还款状态不在 -2～9 的标准字典中"
                    elif field == "LIMIT_BAL" and number <= 0:
                        reason = "信用额度必须大于零"
                    elif field == "AGE" and not 18 <= number <= 120:
                        reason = "年龄必须位于 18～120"
                    if reason:
                        issue(reader.line_num, records, field, reason)
        except csv.Error:
            issue(reader.line_num, records or None, "CSV 结构", "引号或分隔结构无法解析")
    return {
        "original": original,
        "rows": rows,
        "total_errors": total,
        "truncated": total > limit,
        "record_count": records,
        "has_contract_violations": contract_violation,
        "line_policy": "one-based physical record ending line; header is line 1",
    }
