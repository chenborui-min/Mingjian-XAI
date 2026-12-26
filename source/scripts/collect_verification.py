"""Collect current engineering evidence; missing or stale results never pass."""

import argparse
import json
import platform
import xml.etree.ElementTree as ET

import httpx
from mingjian.common import atomic_bytes, atomic_json, file_hash, now
from mingjian.common import digest as common_digest
from mingjian.config import settings
from mingjian.db import Dataset, Model, transaction
from mingjian.experiments import source_fingerprint
from sqlalchemy import select


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--allow-incomplete", action="store_true")
    args = parser.parse_args()
    root, source = settings().root, source_fingerprint()
    verification = root / ".runtime/verification"
    study = root / "artifacts/studies/mingjian-2026-v1"
    checks, evidence = {}, {}

    def require(condition, reason):
        if not condition:
            raise ValueError(reason)

    def read(path):
        path = root / path
        evidence[path.relative_to(root).as_posix()] = file_hash(path)
        return json.loads(path.read_text(encoding="utf-8"))

    def check(name, operation):
        try:
            checks[name] = {"passed": True, "details": operation()}
        except Exception as error:
            checks[name] = {"passed": False, "reason": f"{type(error).__name__}: {error}"}

    def current(name):
        value = read(verification / name)
        actual_source = value.get("source_hash") or (
            common_digest(value["source_files"]) if "source_files" in value else None
        )
        require(actual_source == source, "Different backend version")
        require(value.get("passed") is True, "No successful completed result")
        return value

    def junit(name):
        path = verification / name
        evidence[path.relative_to(root).as_posix()] = file_hash(path)
        suites = list(ET.parse(path).getroot().iter("testsuite"))
        counts = {
            k: sum(int(s.get(k, "0")) for s in suites) for k in ("tests", "failures", "errors", "skipped")
        }
        require(
            counts["tests"] >= 72 and not any(counts[k] for k in ("failures", "errors", "skipped")),
            "Full 72-test regression must pass",
        )
        return counts

    def browser(folder):
        stats = read(folder / "playwright-results.json")["stats"]
        provenance = read(folder / "browser-provenance.json")
        require(provenance["served_assets_match_local_build"], "Served frontend differs from tested build")
        for name, checksum in {**provenance["source_files"], **provenance["served_assets"]}.items():
            require(
                file_hash(root / name) == checksum,
                "Browser evidence belongs to a different frontend: " + name,
            )
        require(
            file_hash(root / "frontend/e2e/workbench.spec.ts") == provenance["e2e_sha256"],
            "Browser harness changed since verification",
        )
        require(
            stats["expected"] >= 5 and stats["unexpected"] == stats["flaky"] == stats["skipped"] == 0,
            "All five browser flows must pass without retries or skips",
        )
        paths = sorted(folder.glob("0*-accessibility.json"))
        require(len(paths) == 8, "Eight page accessibility records are required")
        for path in paths:
            require(
                not any(v["impact"] in {"serious", "critical"} for v in read(path)["violations"]),
                "Serious accessibility violation: " + path.name,
            )
        return stats

    def portability(name):
        value = current(name)
        require(
            len(value["models"]) == 72 and all(m["passed"] for m in value["models"]),
            "All 72 model bundles must pass",
        )
        return {
            "models": 72,
            "maximum_probability_error": max(m["max_absolute_error"] for m in value["models"]),
        }

    check("windows_backend", lambda: junit("backend-current-junit.xml"))
    check("windows_browser", lambda: browser(verification))
    check("linux_browser", lambda: browser(verification / "container-browser"))
    check("fresh_windows_cpu_install", lambda: current("clean-install-windows.json"))
    check("fresh_windows_regression", lambda: junit("backend-clean-junit.xml"))
    check("windows_72_model_portability", lambda: portability("model-portability-clean-windows.json"))
    check("linux_72_model_portability", lambda: portability("model-portability-linux.json"))
    check("linux_deployment", lambda: current("container-verification.json"))
    check("linux_postgres", lambda: current("postgres-linux.json"))
    check("linux_postgres_regression", lambda: junit("postgres-linux-junit.xml"))

    def celery():
        value = current("celery-linux.json")
        require(
            value["pool"] == "prefork" and len(value["checks"]) >= 4,
            "Four real Linux prefork fault checks required",
        )
        return value

    check("linux_prefork_faults", celery)
    check("actual_broker_outage_recovery", lambda: current("container-broker-fault.json"))
    check("api_performance", lambda: current("api-performance.json"))
    check("database_and_artifact_restore", lambda: current("backup-restore.json"))

    def relocation():
        value = current("offline-release-restore.json")
        require(
            value["registered_models"] == 72 and len(value["cases"]) == 12,
            "Relocated payload must validate all models and six families on both datasets",
        )
        require(
            len(value["real_owned_process_jobs"]) == 3 and value["compiled_frontend_served"],
            "Actual relocated explanation and ZIP export required",
        )
        payload = root / value["payload_directory"]
        require(
            payload.resolve().is_relative_to(root / ".runtime/release-staging"), "Unexpected restore location"
        )
        require(
            file_hash(payload / "release-manifest.json") == value["manifest_sha256"],
            "Restored manifest changed",
        )
        return value

    check("offline_release_restore", relocation)

    def runtime():
        value = read(verification / "runtime-consistency.json")
        require(
            value.get("source_hash") == source and len(value["model_validations"]) == 72,
            "Current source and all 72 model validations required",
        )
        require(
            value["queue_priority_matches"] and value["old_model_replay_matches"],
            "Offline/online/queue and historical model replay must agree",
        )
        return value

    check("online_offline_replay_consistency", runtime)

    def development():
        value = read(study / "development-state.json")
        require(
            value["source_hash"] == source and len(value["policies"]) == 10 and len(value["pilots"]) == 2,
            "Current full development stage incomplete",
        )
        return {"policies": 10, "budget_pilots": 2}

    check("full_development", development)

    def formal():
        from mingjian.study import load_frozen_study

        frozen = load_frozen_study("mingjian-2026-v1")
        require(frozen["source_hash"] == source, "Frozen backend differs")
        state = read(study / "final-state.json")
        require(len(state["runs"]) == 110, "All 110 registered final runs required")
        for run in state["runs"].values():
            folder = root / run["path"]
            manifest = read(folder / "artifact_manifest.json")
            for name, digest in manifest["files"].items():
                path = folder / name
                require(path.resolve().is_relative_to(folder.resolve()), "Artifact path escapes run")
                require(file_hash(path) == digest, "Formal artifact checksum mismatch: " + name)
        summary = read(study / "study-summary.json")
        claims = read(study / "claim-registry.json")
        require(
            len(summary["prediction_by_seed"]) == 60 and len(claims) == 4, "Complete aggregation required"
        )
        return {"runs": 110, "claims": [{"id": c["id"], "status": c["status"]} for c in claims]}

    check("confirmatory_study", formal)

    def figures():
        folder = root / "artifacts/evidence-figures/mingjian-2026-v1"
        index, reviews = read(folder / "index.json"), read(folder / "visual-review.json")
        require(
            index["source_hash"] == source and index["generated"] == index["reviewed"] == 17,
            "All 17 current figures must be generated and visually reviewed",
        )
        for code, entry in index["figures"].items():
            require(
                reviews[code]["passed"] and reviews[code]["files"] == entry["files"],
                "Visual review hash mismatch",
            )
            provenance = read(folder / (code + ".provenance.json"))
            for name, digest in provenance["source_files"].items():
                require(file_hash(root / name) == digest, "Figure input changed: " + name)
            for name, digest in entry["files"].items():
                require(file_hash(folder / name) == digest, "Figure image changed: " + name)
        return {"generated_and_reviewed": 17}

    check("evidence_figures", figures)
    with transaction() as session:
        datasets = session.scalars(select(Dataset).order_by(Dataset.created_at)).all()
        model_count = len(session.scalars(select(Model)).all())
    summary = {
        "collected_at": now(),
        "python": platform.python_version(),
        "source_hash": source,
        "checks_passed": all(c["passed"] for c in checks.values()),
        "checks": checks,
        "evidence_files": evidence,
        "model_count": model_count,
        "datasets": [
            {"id": d.id, "task": d.task, "checksum": d.checksum, "test_unsealed": d.profile["test_unsealed"]}
            for d in datasets
        ],
        "report_and_slides": "deferred_pending_user_engineering_review",
    }
    atomic_json(verification / "engineering-verification.json", summary)
    rows = [
        f"| {name} | {'通过' if value['passed'] else '待完成 / 未通过'} | "
        + ("实际证据已核对" if value["passed"] else value["reason"].replace("|", "/"))
        + " |"
        for name, value in checks.items()
    ]
    text = "# 工程实际验收记录\n\n" + f"采集时间：{summary['collected_at']}；源码：`{source}`。\n\n"
    text += (
        "总体：**" + ("全部已列检查通过" if summary["checks_passed"] else "工程验收尚未全部完成") + "**。\n\n"
    )
    text += "| 检查 | 状态 | 说明 |\n|---|---|---|\n" + "\n".join(rows)
    text += "\n\n原始证据文件 SHA256 见 `.runtime/verification/engineering-verification.json`。"
    text += "Linux 当前使用独立回环端口的 host-network 验收覆盖配置；不能据此宣称生产 bridge 网络已验证。"
    text += "统计假设是否成立以冻结协议与实际区间为准。报告与 PPT 待用户校验工程后制作。\n"
    atomic_bytes(root / "docs/ENGINEERING_STATUS.md", text.encode("utf-8"))
    response = httpx.get(f"http://127.0.0.1:{settings().port}/openapi.json", timeout=30)
    response.raise_for_status()
    atomic_json(root / "docs/openapi.json", response.json())
    names = [
        "README.md",
        "pyproject.toml",
        "requirements-lock.txt",
        "requirements-linux-lock.txt",
        "requirements-windows-cpu-lock.txt",
        "frontend/package-lock.json",
        "Dockerfile",
        "Dockerfile.offline",
        "compose.yaml",
        "compose.validation-host.yaml",
    ]
    sources = [root / name for name in names]
    for folder in ("backend", "frontend/src", "frontend/e2e", "scripts", "docs", "configs", ".github"):
        sources.extend(
            p
            for p in (root / folder).rglob("*")
            if p.is_file()
            and "__pycache__" not in p.parts
            and p.suffix in {".py", ".ps1", ".ts", ".tsx", ".css", ".md", ".json", ".yml", ".yaml"}
        )
    atomic_json(
        verification / "source-manifest.json",
        {
            "at": now(),
            "source_hash": source,
            "files": {
                p.relative_to(root).as_posix(): file_hash(p) for p in sorted(set(sources)) if p.exists()
            },
        },
    )
    print(f"Current checks passed: {sum(c['passed'] for c in checks.values())}/{len(checks)}")
    if not summary["checks_passed"] and not args.allow_incomplete:
        raise SystemExit("Engineering verification incomplete; see recorded failing/missing evidence")


if __name__ == "__main__":
    main()
