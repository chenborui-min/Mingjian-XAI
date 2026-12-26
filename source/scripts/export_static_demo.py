# -*- coding: utf-8 -*-
"""Export a read-only snapshot of the real 明鉴 system for the static GitHub Pages demo.

用法（本地 API 已启动）:
    ./.venv/Scripts/python.exe scripts/export_static_demo.py

输出:
    frontend/public/demo-data.json
    frontend/public/demo-data/template-<dataset_id>.csv

注意：数据全部来自真实本地服务的 API 响应（admin 视角），仅做体积裁剪；
不伪造预测、解释或实验结果。裁剪只删除界面不用的字段并下采样曲线。
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import sys
import urllib.request
import urllib.error
from collections import defaultdict

BASE = os.environ.get("MINGJIAN_API", "http://127.0.0.1:8181/api/v1")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "frontend", "public", "demo-data.json")
TEMPLATE_DIR = os.path.join(ROOT, "frontend", "public", "demo-data")

case_ids_real = [
    "eb0a5787-4b07-4d13-af58-546174d07091",  # credit xgboost 边界复核 #2364
    "1a84d529-0654-48ce-9a2a-93df78d04b7d",  # credit xgboost 模型误判对照 #54
    "a9a5cccb-f223-4f16-9e79-3d9b7b1c26d6",  # credit tree 边界复核 #3165
    "ef7f68e8-8a45-46e3-b4aa-218739174d27",  # credit tabnet 边界复核 #769
    "3113a72a-9c37-4a37-a181-5d3d31233760",  # credit ebm 边界复核 #20436
    "d7239689-2a16-4269-b845-e4e04598eaef",  # bank xgboost 边界复核 #31534
    "2e616f46-5245-46ea-8ced-8e386abca51b",  # bank xgboost 模型误判对照 #31099
]


class Client:
    def __init__(self, username: str, password: str):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )
        self.call("POST", "/auth/login", {"username": username, "password": password})

    def call(self, method: str, path: str, data=None):
        req = urllib.request.Request(
            BASE + path,
            data=(json.dumps(data).encode("utf-8") if data is not None else None),
            headers={"Content-Type": "application/json"},
            method=method,
        )
        with self.opener.open(req, timeout=120) as r:
            raw = r.read()
            ctype = r.headers.get("Content-Type", "")
            if "json" in ctype:
                return json.loads(raw.decode("utf-8"))
            return raw.decode("utf-8-sig", "ignore")


def downsample(seq, n):
    if not isinstance(seq, list) or len(seq) <= n:
        return seq
    step = (len(seq) - 1) / (n - 1)
    return [seq[round(i * step)] for i in range(n)]


def prune_scores(s: dict, n: int = 36) -> dict:
    """Keep headline metrics; downsample PR/ROC curves; keep calibration."""
    if not isinstance(s, dict):
        return s
    out = dict(s)
    for k in ("pr_curve", "roc_curve"):
        c = out.get(k)
        if isinstance(c, dict):
            out[k] = {kk: downsample(vv, n) for kk, vv in c.items()}
    return out


def prune_experiment(e: dict) -> dict:
    e = dict(e)
    s = dict(e.get("summary") or {})
    for k in ("protocol", "source_hash", "requested_limit", "started_at", "note"):
        s.pop(k, None)
    for k in ("metrics", "base_metrics"):
        if k in s:
            s[k] = prune_scores(s[k])
    e["summary"] = s
    return e


def prune_model(m: dict) -> dict:
    m = dict(m)
    man = dict(m.get("manifest") or {})
    keep = {
        "format", "model_id", "dataset_id", "family", "name", "seed", "profile",
        "created_at", "threshold", "feature_names", "positive_label",
        "negative_label", "config", "metrics", "evaluation_split",
        "evaluation_note", "training_seconds", "size_bytes", "global_importance",
        "capabilities", "mlflow_run_id", "tracking_error", "variant_note",
    }
    man = {k: v for k, v in man.items() if k in keep}
    if "metrics" in man:
        man["metrics"] = prune_scores(man["metrics"])
    m["manifest"] = man
    return m


def main():
    creds = json.load(
        open(os.path.join(ROOT, ".runtime", "credentials.json"), encoding="utf-8")
    )
    api = Client("admin", creds["admin"]["password"])

    print("fetch base collections ...")
    overview = api.call("GET", "/overview")
    datasets = api.call("GET", "/datasets")
    models = api.call("GET", "/models")
    cases_all = api.call("GET", "/cases")
    experiments = api.call("GET", "/experiments")
    policies = api.call("GET", "/policies")

    # ---- case selection: 7 real dev cases + 3 reviewed cases ----
    by_id = {c["id"]: c for c in cases_all}
    selected_ids = [i for i in case_ids_real if i in by_id]
    reviewed = [c for c in cases_all if c.get("state") == "reviewed" and c["id"] not in selected_ids]
    reviewed.sort(key=lambda c: c.get("created_at") or "")
    reviewed = reviewed[-3:]
    for i, c in enumerate(reviewed, 1):
        by_id[c["id"]]["title"] = f"真实开发案例 · 复核完成 #{i}"
    selected_ids += [c["id"] for c in reviewed]

    cases = []
    case_details, traces = {}, {}
    for cid in selected_ids:
        detail = api.call("GET", "/cases/" + cid)
        trace = api.call("GET", "/cases/" + cid + "/trace")
        case_details[cid] = detail
        traces[cid] = trace
        row = dict(by_id[cid])
        if row.get("title") != (detail.get("title") or ""):
            detail["title"] = row["title"]
        cases.append(row)
    print("cases", len(cases), "details bytes",
          sum(len(json.dumps(v)) for v in case_details.values()))

    # ---- records + templates ----
    records, templates = {}, {}
    os.makedirs(TEMPLATE_DIR, exist_ok=True)
    for ds in datasets:
        rec = api.call("GET", f"/datasets/{ds['id']}/records?limit=50")
        records[ds["id"]] = rec
        try:
            csv = api.call("GET", f"/datasets/{ds['id']}/template")
        except urllib.error.HTTPError as e:
            print("skip template for", ds["name"], e.code)
            continue
        name = f"template-{ds['id']}.csv"
        with open(os.path.join(TEMPLATE_DIR, name), "w", encoding="utf-8-sig", newline="") as f:
            f.write(csv)
        templates[ds["id"]] = name

    # ---- models (pruned) ----
    models = [prune_model(m) for m in models]

    # ---- experiments (pruned) + attention details aggregated ----
    experiments = [prune_experiment(e) for e in experiments]
    exp_details = {}
    att = [e for e in experiments if e.get("kind") == "attention" and e.get("status") == "completed"]
    print("attention experiments", len(att))
    for e in att:
        d = api.call("GET", "/experiments/" + e["id"])
        rows = (d.get("summary") or {}).get("rows") or []
        agg = defaultdict(list)
        for r in rows:
            agg[(r.get("method"), r.get("replaced_fields"))].append(
                float(r.get("mean_absolute_probability_change") or 0.0)
            )
        small_rows = [
            {
                "method": k[0],
                "replaced_fields": k[1],
                "mean_absolute_probability_change": sum(v) / len(v),
                "n": len(v),
            }
            for k, v in sorted(agg.items())
        ]
        exp_details[e["id"]] = {
            "id": e["id"],
            "kind": "attention",
            "status": "completed",
            "summary": {
                "id": e["id"],
                "suite": "attention",
                "profile": e["summary"].get("profile"),
                "seed": e["summary"].get("seed"),
                "split": e["summary"].get("split"),
                "n": e["summary"].get("n"),
                "status": "completed",
                "seconds": e["summary"].get("seconds"),
                "rows": small_rows,
            },
        }
    print("attention detail total bytes", sum(len(json.dumps(v)) for v in exp_details.values()))

    # ---- overview counts aligned to demo snapshot ----
    overview["cases"] = len(cases)
    overview["pending_review"] = sum(1 for c in cases if c.get("state") == "review_required")
    overview["evidence"] = sum(len(d.get("evidence") or []) for d in case_details.values())
    overview["jobs"] = []
    overview["models"] = len(models)

    fixture = {
        "generated_at": "2026-12-26",
        "note": "只读演示快照：全部来自本地真实服务响应，仅裁剪体积；未伪造预测或实验结果。",
        "user": {"id": "demo-analyst", "username": "演示用户", "role": "analyst"},
        "overview": overview,
        "datasets": datasets,
        "models": models,
        "cases": cases,
        "case_details": case_details,
        "traces": traces,
        "records": records,
        "templates": templates,
        "experiments": experiments,
        "experiment_details": exp_details,
        "policies": policies,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(fixture, f, ensure_ascii=False, separators=(",", ":"))
    size = os.path.getsize(OUT)
    print("wrote", OUT, f"{size/1024/1024:.2f} MB", "cases", len(cases),
          "models", len(models), "experiments", len(experiments),
          "exp_details", len(exp_details), "policies", len(policies))


if __name__ == "__main__":
    main()
