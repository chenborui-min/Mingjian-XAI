"""Exercise the real local deployment and save evidence without logging credentials."""

import json
import time

import httpx
import numpy as np
import pandas as pd
from mingjian.common import atomic_json, now
from mingjian.config import settings
from mingjian.experiments import source_fingerprint


def main():
    root = settings().root
    accounts = json.loads((root / ".runtime/credentials.json").read_text(encoding="utf-8"))
    client = httpx.Client(base_url=f"http://127.0.0.1:{settings().port}/api/v1", timeout=120)

    def get(path):
        response = client.get(path)
        response.raise_for_status()
        return response.json()

    def post(path, values):
        response = client.post(path, json=values)
        response.raise_for_status()
        return response.json()

    login = post("/auth/login", {"username": "admin", "password": accounts["admin"]["password"]})
    client.headers["x-csrf-token"] = login["csrf_token"]
    validations = []
    for model in get("/models"):
        check = post("/models/" + model["id"] + "/validate", {})
        assert all(v for k, v in check.items() if k != "checked_at")
        validations.append({"id": model["id"], "family": model["family"], "checks": check})
    demo = json.loads((root / ".runtime/demo-cases.json").read_text(encoding="utf-8"))
    demonstrated_models = {row["model_id"] for row in demo}
    policies = [
        p
        for p in get("/policies")
        if p["manifest"]["full_development_validation"] and p["model_id"] in demonstrated_models
    ]
    if not policies:
        raise RuntimeError("Complete full D_rank / D_gate development validation first")
    policy = policies[0]
    if not policy["active"]:
        post("/policies/" + policy["id"] + "/publish", {})
    case = next(row for row in demo if row["model_id"] == policy["model_id"])
    job = post("/explanations", {"prediction_id": case["prediction_id"], "refresh": True})
    for _ in range(240):
        job = get("/jobs/" + job["id"])
        if job["state"] in {"succeeded", "failed", "cancelled", "interrupted", "timeout"}:
            break
        time.sleep(1)
    assert job["state"] == "succeeded", job.get("error")
    served = job["result"]["diagnostics"]["review_policy"]
    experiment = get("/experiments/" + policy["experiment_id"])
    result = pd.read_parquet(root / experiment["path"] / "review_ranking_results.parquet")
    expected = float(result.loc[result.row_id == case["source_row"], "B5_explanation_enhanced"].iloc[0])
    assert np.isclose(served["score"], expected, rtol=0, atol=1e-8), (served["score"], expected)
    queue_case = next(row for row in get("/cases") if row["id"] == case["case_id"])
    assert queue_case["review_priority"]["policy_id"] == policy["id"]
    assert np.isclose(queue_case["review_priority"]["score"], expected, rtol=0, atol=1e-8)
    replay = post("/cases/" + case["case_id"] + "/replay", {"prediction_id": case["prediction_id"]})
    assert replay["matches"]
    datasets = get("/datasets")
    opened = [d for d in datasets if d["test_unsealed"]]
    if opened:
        from mingjian.study import load_frozen_study

        frozen = load_frozen_study("mingjian-2026-v1")
        for dataset in opened:
            protocol = dataset["frozen_protocol"]
            assert protocol["source_hash"] == frozen["source_hash"] == source_fingerprint()
            assert protocol["study_id"] == frozen["study_id"]
            assert (
                protocol["dataset_checksum"]
                == dataset["checksum"]
                == frozen["datasets"][dataset["task"]]["checksum"]
            )
    output = {
        "source_hash": source_fingerprint(),
        "verified_at": now(),
        "model_validations": validations,
        "policy_id": policy["id"],
        "model_id": policy["model_id"],
        "case_id": case["case_id"],
        "source_row": case["source_row"],
        "offline_priority": expected,
        "online_priority": served["score"],
        "queue_priority_matches": True,
        "old_model_replay_matches": replay["matches"],
        "final_tests_sealed": not opened,
        "final_test_state": "open_under_existing_frozen_protocol" if opened else "sealed",
        "individual_final_test_records_read": False,
    }
    atomic_json(root / ".runtime/verification/runtime-consistency.json", output)
    print(f"Validated {len(validations)} real model packages; offline / online / queue policy scores agree.")


if __name__ == "__main__":
    main()
