"""Measure real API inference, cache reads and uncached asynchronous explanation."""

import argparse
import json
import platform
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import numpy as np
import psutil
import torch
from mingjian.common import atomic_json, now
from mingjian.experiments import source_fingerprint
from mingjian.models import get_model, load_bundle
from threadpoolctl import threadpool_limits


def distribution(values):
    return {
        "n": len(values),
        "p50_ms": float(np.percentile(values, 50)),
        "p95_ms": float(np.percentile(values, 95)),
        "p99_ms": float(np.percentile(values, 99)),
        "min_ms": min(values),
        "max_ms": max(values),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8183")
    parser.add_argument(
        "--credentials", type=Path, default=Path(".runtime/verification/container-credentials.json")
    )
    parser.add_argument("--samples", type=int, default=32)
    parser.add_argument("--restart-container-api", action="store_true")
    args = parser.parse_args()
    torch.set_num_threads(4)
    limits = threadpool_limits(4)
    if not 20 <= args.samples <= 100:
        parser.error("Use 20 to 100 independent cases per concurrency level")
    if args.restart_container_api:
        if args.url.rstrip("/") != "http://localhost:8183":
            parser.error("Restart only the isolated verification stack")
        from container_validation import compose

        compose("restart", "api")
    for _ in range(90):
        try:
            if httpx.get(args.url + "/api/v1/health", timeout=2).status_code == 200:
                break
        except httpx.HTTPError:
            pass
        time.sleep(1)
    credentials = json.loads(args.credentials.read_text(encoding="utf-8"))
    client = httpx.Client(
        base_url=args.url + "/api/v1",
        timeout=120,
        limits=httpx.Limits(max_connections=16, max_keepalive_connections=16),
    )

    def get(path):
        response = client.get(path)
        response.raise_for_status()
        return response.json()

    def post(path, body):
        response = client.post(path, json=body)
        response.raise_for_status()
        return response.json()

    login = post("/auth/login", {"username": "admin", "password": credentials["admin"]["password"]})
    client.headers["x-csrf-token"] = login["csrf_token"]
    report = {
        "started_at": now(),
        "source_hash": source_fingerprint(),
        "url": args.url,
        "api_restarted_before_measurement": args.restart_container_api,
        "hardware": {
            "platform": platform.platform(),
            "logical_cpus": psutil.cpu_count(),
            "physical_cpus": psutil.cpu_count(logical=False),
            "host_ram_gib": psutil.virtual_memory().total / 2**30,
        },
        "input_split": "D_gate",
        "datasets": {},
        "samples": [],
        "passed": False,
        "scope": "loopback HTTP including authentication and DB commits; warm inference uses distinct never-predicted cases; cached reads measured separately",
    }
    output = Path(".runtime/verification/api-performance.json")
    atomic_json(output, report)
    models = get("/models")
    for dataset in get("/datasets"):
        model = next(m for m in models if m["dataset_id"] == dataset["id"] and m["active"])
        bundle = load_bundle(get_model(model["id"]))
        rows = []
        for offset in range(0, args.samples * 3 + 1, 100):
            rows.extend(
                get(f"/datasets/{dataset['id']}/records?split=D_gate&offset={offset}&limit=100")["items"]
            )
        rows = rows[: args.samples * 3 + 1]
        cases = []
        for i, row in enumerate(rows):
            values = {k: v for k, v in row.items() if k != "row_id"}
            item = post(
                "/cases",
                {
                    "dataset_id": dataset["id"],
                    "source_row": int(row["row_id"]),
                    "title": f"隔离性能验证 · {dataset['task']} · {time.time_ns()} · {i}",
                    "values": values,
                },
            )
            cases.append((item["id"], values))

        def predict(item, bundle=bundle, model_id=model["id"]):
            case_id, values = item
            started = time.perf_counter()
            prediction = post("/predictions", {"case_id": case_id})
            elapsed = (time.perf_counter() - started) * 1000
            reference_frame = bundle.as_frame(values)
            expected_array = bundle.probability(reference_frame)
            expected = float(expected_array[0])
            float32 = (
                expected_array.dtype.itemsize <= 4
                or bundle.base_probability(reference_frame).dtype.itemsize <= 4
            )
            tolerance = (
                5e-6
                if bundle.family in {"tabnet", "ft_transformer"}
                else 4 * np.finfo(np.float32).eps
                if float32
                else 1e-8
            )
            assert prediction["model_id"] == model_id
            assert abs(prediction["snapshot"]["probability"] - expected) <= tolerance
            assert (prediction["snapshot"]["probability"] >= bundle.threshold) == (
                expected >= bundle.threshold
            )
            return {
                "case_id": case_id,
                "prediction_id": prediction["id"],
                "http_ms": elapsed,
                "pipeline_ms": prediction["snapshot"]["seconds"] * 1000,
                "probability": prediction["snapshot"]["probability"],
                "absolute_error_from_reference": abs(prediction["snapshot"]["probability"] - expected),
                "reference_tolerance": float(tolerance),
                "threshold_decision_matches": True,
            }

        cold = predict(cases[0])
        result = {
            "model_id": model["id"],
            "model_family": model["family"],
            "model_checksum": model["checksum"],
            "first_prediction": cold,
            "warm_predictions": {},
        }
        for level, concurrency in enumerate((1, 4, 8)):
            selected = cases[1 + level * args.samples : 1 + (level + 1) * args.samples]
            started = time.perf_counter()
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                observations = list(pool.map(predict, selected))
            total = time.perf_counter() - started
            result["warm_predictions"][str(concurrency)] = {
                **distribution([v["http_ms"] for v in observations]),
                "observed_batch_seconds": total,
                "requests_per_second": len(observations) / total,
                "distinct_case_predictions": True,
                "throughput_scope": "client reference checks included between requests; conservative client-observed throughput",
            }
            report["samples"].extend(
                {"dataset_id": dataset["id"], "concurrency": concurrency, **v} for v in observations
            )
        reads = []
        for _ in range(64):
            started = time.perf_counter()
            get("/cases/" + cases[0][0])
            reads.append((time.perf_counter() - started) * 1000)
        result["prepared_case_reads"] = distribution(reads)
        # A fresh case has no explanation evidence. Refresh forces actual compute.
        started = time.perf_counter()
        task = post("/explanations", {"prediction_id": cold["prediction_id"], "refresh": True})
        queued = time.perf_counter()
        for _ in range(300):
            job = get("/jobs/" + task["id"])
            if job["state"] in {"succeeded", "failed", "timeout", "cancelled", "interrupted"}:
                break
            time.sleep(0.25)
        assert job["state"] == "succeeded", job.get("error")
        result["uncached_standard_explanation"] = {
            "job_id": job["id"],
            "enqueue_ms": (queued - started) * 1000,
            "end_to_end_seconds": time.perf_counter() - started,
            "compute_seconds": job["result"]["seconds"],
            "cache_hit": job["result"].get("cache_hit", False),
            "n_measured": 1,
            "not_a_p95_estimate": True,
        }
        result["single_concurrency_targets"] = {
            "warm_prediction_p95_500ms": result["warm_predictions"]["1"]["p95_ms"] <= 500,
            "prepared_case_read_p95_300ms": result["prepared_case_reads"]["p95_ms"] <= 300,
        }
        report["datasets"][dataset["task"]] = result
        atomic_json(output, report)
        print(dataset["task"], "actual HTTP benchmark complete", flush=True)
    report.update(
        finished_at=now(),
        passed=all(all(d["single_concurrency_targets"].values()) for d in report["datasets"].values()),
    )
    atomic_json(output, report)
    if not report["passed"]:
        raise RuntimeError("Some measured latency targets were not met; raw observations retained")
    del limits


if __name__ == "__main__":
    main()
