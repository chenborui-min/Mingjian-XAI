"""Publish frozen development-selected families using the first registered seed."""

import argparse
import json
from pathlib import Path

import httpx
from mingjian.common import atomic_json, now
from mingjian.config import settings
from mingjian.study import load_frozen_study


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8181")
    parser.add_argument("--credentials", type=Path, default=Path(".runtime/credentials.json"))
    parser.add_argument("--output", default=".runtime/verification/study-demo-publication.json")
    args = parser.parse_args()
    frozen = load_frozen_study("mingjian-2026-v1")
    seed = frozen["config"]["seeds"][0]
    credentials = json.loads(args.credentials.read_text(encoding="utf-8"))
    with httpx.Client(base_url=args.url + "/api/v1", timeout=120) as client:

        def post(path, values):
            response = client.post(path, json=values)
            response.raise_for_status()
            return response.json()

        auth = post("/auth/login", {"username": "admin", "password": credentials["admin"]["password"]})
        client.headers["x-csrf-token"] = auth["csrf_token"]
        models = client.get("/models").json()
        policies = client.get("/policies").json()
        published = []
        for task, family in frozen["selected_families"].items():
            key = f"{task}/{family}/{seed}"
            model, policy = frozen["models"][key], frozen["policies"][key]
            actual = next(m for m in models if m["id"] == model["id"])
            assert actual["checksum"] == model["checksum"]
            if not actual["active"]:
                post("/models/" + model["id"] + "/publish", {})
            if not next(p for p in policies if p["id"] == policy["id"])["active"]:
                post("/policies/" + policy["id"] + "/publish", {})
            published.append(
                {
                    "task": task,
                    "family": family,
                    "seed": seed,
                    "model_id": model["id"],
                    "policy_id": policy["id"],
                }
            )
    atomic_json(
        settings().root / args.output,
        {
            "at": now(),
            "source_hash": frozen["source_hash"],
            "passed": True,
            "selection": "D_tune mean AP across five seeds; first registered seed for demonstration",
            "test_metric_used_for_selection": False,
            "published": published,
            "url": args.url,
        },
    )
    print(
        "Published development-selected representative versions:",
        ", ".join(p["task"] + "/" + p["family"] for p in published),
    )


if __name__ == "__main__":
    main()
