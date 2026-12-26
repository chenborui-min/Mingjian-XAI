"""Exercise an offline payload from its own environment and relocated code path."""

import argparse
import io
import json
import os
import subprocess
import zipfile
from pathlib import Path


def child(root):
    import mingjian
    import torch
    from fastapi.testclient import TestClient
    from mingjian.api import create_app
    from mingjian.common import atomic_json, digest, file_hash, now, plain
    from mingjian.data import get_dataset, load_frame
    from mingjian.experiments import source_fingerprint
    from mingjian.jobs import execute_isolated
    from threadpoolctl import threadpool_limits

    torch.set_num_threads(4)
    limits = threadpool_limits(4)
    if not Path(mingjian.__file__).resolve().is_relative_to(root / "backend"):
        raise RuntimeError("Smoke test imported original code instead of relocated source")
    manifest = json.loads((root / "release-manifest.json").read_text(encoding="utf-8"))
    assert source_fingerprint() == manifest["source_hash"]
    credentials = json.loads((root / ".runtime/credentials.json").read_text(encoding="utf-8"))
    records, jobs = [], []
    with TestClient(create_app()) as client:
        assert client.get("/").status_code == 200

        def post(path, body):
            response = client.post("/api/v1" + path, json=body)
            response.raise_for_status()
            return response.json()

        auth = post("/auth/login", {"username": "admin", "password": credentials["admin"]["password"]})
        client.headers["x-csrf-token"] = auth["csrf_token"]
        models = client.get("/api/v1/models").json()
        assert len(models) == 72
        for model in models:
            result = post("/models/" + model["id"] + "/validate", {})
            assert all(v for k, v in result.items() if k != "checked_at")
        datasets = client.get("/api/v1/datasets").json()
        for dataset in datasets:
            data = get_dataset(dataset["id"])
            frame = load_frame(data)
            row = frame[frame.split == "D_gate"].iloc[0]
            values = plain(row[[f["key"] for f in data.profile["fields"]]].to_dict())
            for family in ("logistic", "tree", "ebm", "xgboost", "tabnet", "ft_transformer"):
                model = next(m for m in models if m["dataset_id"] == data.id and m["family"] == family)
                case = post(
                    "/cases",
                    {
                        "dataset_id": data.id,
                        "source_row": int(row.row_id),
                        "title": "离线迁移验收 · " + data.task + " · " + family,
                        "values": values,
                    },
                )
                prediction = post("/predictions", {"case_id": case["id"], "model_id": model["id"]})
                assert post("/cases/" + case["id"] + "/replay", {"prediction_id": prediction["id"]})[
                    "matches"
                ]
                records.append(
                    {
                        "case_id": case["id"],
                        "prediction_id": prediction["id"],
                        "dataset": data.task,
                        "family": family,
                        "replay_matches": True,
                    }
                )
                if family == "xgboost":
                    task = post("/explanations", {"prediction_id": prediction["id"], "refresh": True})
                    execute_isolated(task["id"], timeout=300)
                    job = client.get("/api/v1/jobs/" + task["id"]).json()
                    assert job["state"] == "succeeded", job.get("error")
                    provenance = job["result"]["provenance"]
                    expected_key = digest(
                        {
                            "parameters": {"mode": "standard", "seed": 17},
                            "kind": "explanation",
                            "input_hash": prediction["snapshot"]["input_hash"],
                            "model_checksum": model["checksum"],
                            "model_id": model["id"],
                            "background_hash": model["manifest"]["background_hash"],
                            "target_class": 1,
                            "policy_id": provenance["policy_id"],
                            "source_hash": manifest["source_hash"],
                            "audit_versions": [],
                        }
                    )
                    assert provenance["cache_key"] == expected_key
                    jobs.append({"job_id": task["id"], "kind": "explanation", "state": job["state"]})
        task = post("/exports", {"case_id": records[0]["case_id"]})
        execute_isolated(task["id"], timeout=300)
        archive = client.get("/api/v1/exports/" + task["id"] + "/download")
        assert archive.status_code == 200
        with zipfile.ZipFile(io.BytesIO(archive.content)) as bundle:
            assert bundle.testzip() is None
            assert "manifest.json" in bundle.namelist()
        jobs.append({"job_id": task["id"], "kind": "export", "state": "succeeded"})
    result = {
        "at": now(),
        "passed": True,
        "source_hash": source_fingerprint(),
        "registered_models": 72,
        "cases": records,
        "real_owned_process_jobs": jobs,
        "compiled_frontend_served": True,
        "relocated_module": str(Path(mingjian.__file__).resolve()),
        "release_status": manifest["status"],
        "manifest_sha256": file_hash(root / "release-manifest.json"),
        "test_split_used": "D_gate",
    }
    atomic_json(root / ".runtime/relocation-smoke.json", result)
    del limits
    print(
        "Relocated offline application: 72 models, 12 predictions/replays, two explanations, ZIP export PASS"
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path)
    parser.add_argument("--child", action="store_true")
    args = parser.parse_args()
    workspace = Path(__file__).resolve().parents[1]
    if args.root is None:
        record = json.loads(
            (workspace / ".runtime/verification/release-build.json").read_text(encoding="utf-8")
        )
        args.root = workspace / record["directory"]
    root = args.root.resolve()
    if args.child:
        child(root)
        return
    python = root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    env = {
        **os.environ,
        "MINGJIAN_ROOT": str(root),
        "MINGJIAN_DATABASE_URL": "sqlite:///.runtime/mingjian.db",
        "MINGJIAN_PORT": "8185",
        "MINGJIAN_EXECUTOR": "local",
        "MINGJIAN_TRAINING_DEVICE": "cpu",
        "PYTHONUTF8": "1",
        **{k: "4" for k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS")},
    }
    subprocess.run(
        [str(python), str(Path(__file__).resolve()), "--child", "--root", str(root)],
        cwd=root,
        env=env,
        check=True,
        timeout=1800,
    )
    from mingjian.common import atomic_json

    result = json.loads((root / ".runtime/relocation-smoke.json").read_text(encoding="utf-8"))
    result["payload_directory"] = root.relative_to(workspace).as_posix()
    atomic_json(workspace / ".runtime/verification/offline-release-restore.json", result)


if __name__ == "__main__":
    main()
