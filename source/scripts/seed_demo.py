"""Create demonstrable cases from real D_gate records, never the sealed test set."""

import argparse
import json
import time

import httpx
import numpy as np
from evidence_source import matches_current_source
from mingjian.common import atomic_json, plain
from mingjian.config import settings
from mingjian.data import load_frame
from mingjian.db import Dataset, Model, transaction
from mingjian.experiments import source_fingerprint
from mingjian.models import load_bundle
from sqlalchemy import select


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--current-source",
        action="store_true",
        help="Retain only evidence matching the current backend when deciding whether to refresh",
    )
    args = parser.parse_args()
    source = source_fingerprint()
    root = settings().root
    credentials = json.loads((root / ".runtime/credentials.json").read_text(encoding="utf-8"))
    client = httpx.Client(base_url=f"http://127.0.0.1:{settings().port}/api/v1", timeout=120)

    def post(path, body):
        response = client.post(path, json=body)
        response.raise_for_status()
        return response.json()

    auth = post("/auth/login", {"username": "admin", "password": credentials["admin"]["password"]})
    client.headers["x-csrf-token"] = auth["csrf_token"]
    existing = client.get("/cases").json()
    records, tasks = [], []
    with transaction() as session:
        datasets = session.scalars(select(Dataset)).all()
        models = session.scalars(select(Model).order_by(Model.created_at)).all()
    for dataset in datasets:
        frame = load_frame(dataset)
        gate = frame[frame.split == "D_gate"]
        families = ("xgboost", "tree", "tabnet", "ebm") if dataset.task == "credit" else ("xgboost",)
        for family in families:
            model = next(m for m in models if m.dataset_id == dataset.id and m.family == family)
            bundle = load_bundle(model)
            probability = bundle.probability(gate[bundle.features])
            label = gate.target.to_numpy()
            indexes = [("边界复核", int(np.argmin(abs(probability - bundle.threshold))))]
            if family == "xgboost":
                errors = np.flatnonzero((probability >= bundle.threshold) != label)
                if len(errors):
                    indexes.append(("模型误判对照", int(errors[0])))
            for kind, index in indexes:
                row = gate.iloc[index]
                title = f"真实开发案例 · {dataset.task} · {family} · {kind} #{int(row.row_id)}"
                case = next((c for c in existing if c["title"] == title), None)
                if not case:
                    values = plain(row[[f["key"] for f in dataset.profile["fields"]]].to_dict())
                    case = post(
                        "/cases",
                        {
                            "dataset_id": dataset.id,
                            "title": title,
                            "source_row": int(row.row_id),
                            "values": values,
                        },
                    )
                prediction = post("/predictions", {"case_id": case["id"], "model_id": model.id})
                detail = client.get("/cases/" + case["id"]).json()
                if not any(
                    e["kind"] == "explanation"
                    and e["prediction_id"] == prediction["id"]
                    and (not args.current_source or matches_current_source(e, source))
                    for e in detail["evidence"]
                ):
                    tasks.append(post("/explanations", {"prediction_id": prediction["id"]})["id"])
                if family == "xgboost" and kind == "边界复核":
                    if not any(
                        e["kind"] == "counterfactual"
                        and e["prediction_id"] == prediction["id"]
                        and e["result"].get("mode") == "historical"
                        and (not args.current_source or matches_current_source(e, source))
                        for e in detail["evidence"]
                    ):
                        tasks.append(
                            post(
                                "/counterfactuals",
                                {"prediction_id": prediction["id"], "budget": 2500, "seconds": 12},
                            )["id"]
                        )
                records.append(
                    {
                        "case_id": case["id"],
                        "prediction_id": prediction["id"],
                        "title": title,
                        "model_id": model.id,
                        "split": "D_gate",
                        "source_row": int(row.row_id),
                    }
                )
                print(title, flush=True)
    for task_id in tasks:
        for _ in range(900):
            job = client.get("/jobs/" + task_id).json()
            if job["state"] in {"succeeded", "failed", "cancelled", "timeout", "interrupted"}:
                print(task_id, job["state"], job.get("error"), flush=True)
                break
            time.sleep(1)
        else:
            raise RuntimeError("Demo task did not finish")
        if job["state"] != "succeeded":
            raise RuntimeError(f"Real task failed: {task_id}: {job.get('error')}")
    atomic_json(root / ".runtime/demo-cases.json", records)
    print(f"Saved {len(records)} real development cases; all {len(tasks)} tasks finished.")


if __name__ == "__main__":
    main()
