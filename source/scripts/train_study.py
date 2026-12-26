"""Resumable preregistered training. Registers versions without changing releases."""

import argparse
import json
import time

import yaml
from mingjian.common import atomic_json, file_hash, now
from mingjian.config import settings
from mingjian.data import download_dataset
from mingjian.db import Model, init_db, transaction
from mingjian.models import train_family, validate_model
from sqlalchemy import select


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="configs/confirmatory-study.yaml")
    parser.add_argument("--families", default="")
    parser.add_argument("--datasets", default="")
    args = parser.parse_args()
    init_db()
    root = settings().root
    config = yaml.safe_load((root / args.config).read_text(encoding="utf-8"))
    folder = root / "artifacts/studies" / config["study_id"]
    folder.mkdir(parents=True, exist_ok=True)
    state_path = folder / "training-state.json"
    state = (
        json.loads(state_path.read_text(encoding="utf-8"))
        if state_path.exists()
        else {"models": {}, "failures": []}
    )
    sources = {
        name: file_hash(root / "backend/src/mingjian" / name)
        for name in ("models.py", "deep.py", "data.py", "compute.py")
    }
    families = args.families.split(",") if args.families else config["families"]
    tasks = args.datasets.split(",") if args.datasets else config["datasets"]
    for task in tasks:
        dataset = download_dataset(task)
        for family in families:
            for seed in config["seeds"]:
                key = f"{task}/{family}/{seed}"
                with transaction() as session:
                    rows = session.scalars(
                        select(Model)
                        .where(Model.dataset_id == dataset.id, Model.family == family)
                        .order_by(Model.created_at)
                    ).all()
                matches = [
                    m
                    for m in rows
                    if m.manifest["seed"] == seed
                    and m.manifest["profile"] == config["training_profile"]
                    and m.manifest.get("training_sources") == sources
                ]
                if matches:
                    model = matches[0]
                    print(f"Retain verified {key}: {model.id}", flush=True)
                else:
                    start = time.monotonic()
                    print(f"START {key} {now()}", flush=True)

                    def progress(a, b, stage="", key=key, start=start):
                        print(f"{key} {stage} {a}/{b} elapsed={time.monotonic() - start:.1f}s", flush=True)

                    try:
                        model = train_family(dataset.id, family, seed, config["training_profile"], progress)
                    except Exception as error:
                        state["failures"].append(
                            {"key": key, "at": now(), "type": type(error).__name__, "message": str(error)}
                        )
                        atomic_json(state_path, state)
                        raise
                validate_model(model)  # Raises on any failed integrity or probability check.
                state["models"][key] = {
                    "id": model.id,
                    "checksum": model.checksum,
                    "dataset_id": dataset.id,
                    "training_sources": sources,
                    "selection_AP": model.manifest["selection_metrics"]["average_precision"],
                }
                state["updated_at"] = now()
                atomic_json(state_path, state)
                print(f"DONE {key}: {model.id}", flush=True)
    print(f"Registered {len(state['models'])} study model versions. Final tests remain sealed.", flush=True)


if __name__ == "__main__":
    main()
