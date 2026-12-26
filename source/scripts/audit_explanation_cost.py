"""Measure actual prediction rows/batches for development explanation budgets."""

import json
import os
import time

import numpy as np
import pandas as pd
import torch
from mingjian.common import atomic_json, digest, file_hash, now
from mingjian.config import settings
from mingjian.data import get_dataset, load_frame
from mingjian.experiments import frame_values, source_fingerprint
from mingjian.explain import lime_explanation, probability_shap
from mingjian.models import get_model, load_bundle
from mingjian.study import read_config, select_families, study_folder
from threadpoolctl import threadpool_limits


class CountedBundle:
    def __init__(self, bundle):
        self.bundle = bundle
        self.rows = self.batches = 0

    def __getattr__(self, name):
        return getattr(self.bundle, name)

    def probability(self, records):
        self.rows += len(records)
        self.batches += 1
        return self.bundle.probability(records)


def main():
    config = read_config()
    threads = config["execution"]["analysis_threads"]
    for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[key] = str(threads)
    torch.set_num_threads(threads)
    limits = threadpool_limits(threads)
    folder = study_folder(config["study_id"])
    training = json.loads((folder / "training-state.json").read_text(encoding="utf-8"))
    selected, _ = select_families(config, training["models"])
    source = source_fingerprint()
    for task in config["datasets"]:
        seed = config["seeds"][0]
        model = get_model(training["models"][f"{task}/{selected[task]}/{seed}"]["id"])
        bundle = load_bundle(model)
        dataset = get_dataset(model.dataset_id)
        frame = load_frame(dataset).query("split == 'D_tune'")
        sample = frame.sample(min(len(frame), config["development"]["explanation_cases"]), random_state=seed)
        out = settings().root / "artifacts/engineering/explanation-cost" / source[:16] / model.id
        out.mkdir(parents=True, exist_ok=True)
        records, curves = [], []
        for row_id, values in zip(sample.row_id, frame_values(sample, dataset), strict=True):
            case = out / f"{int(row_id)}.json"
            signature = digest({"model": model.checksum, "input": values, "source": source, "seed": seed})
            if case.exists():
                sidecar = case.with_suffix(".sha256.json")
                if not sidecar.exists() or json.loads(sidecar.read_text())["sha256"] != file_hash(case):
                    raise RuntimeError("Explanation cost checkpoint integrity failure")
                saved = json.loads(case.read_text(encoding="utf-8"))
                if saved["signature"] != signature:
                    raise RuntimeError("Explanation cost checkpoint identity differs")
                records.extend(saved["records"])
                curves.extend(saved["curves"])
                continue
            case_records, case_curves = [], []
            for permutations in config["development"]["explanation_permutations"]:
                vectors = []
                for repeat in range(3):
                    counted = CountedBundle(bundle)
                    started = time.monotonic()
                    evidence = probability_shap(counted, values, seed + repeat, permutations)
                    vectors.append([r["contribution"] for r in evidence["contributions"]])
                    case_records.append(
                        {
                            "task": task,
                            "row_id": int(row_id),
                            "method": "SHAP",
                            "permutations": permutations,
                            "repeat": repeat,
                            "prediction_rows": counted.rows,
                            "prediction_batches": counted.batches,
                            "seconds": time.monotonic() - started,
                            "additivity_residual": evidence["additivity_residual"],
                        }
                    )
                top = [set(np.argsort(abs(np.asarray(v)))[-5:]) for v in vectors]
                case_curves.append(
                    {
                        "task": task,
                        "row_id": int(row_id),
                        "permutations": permutations,
                        "top5_jaccard": float(np.mean([len(top[0] & v) / len(top[0] | v) for v in top[1:]])),
                        "contribution_std": float(np.asarray(vectors).std(axis=0).mean()),
                    }
                )
            counted = CountedBundle(bundle)
            started = time.monotonic()
            evidence = lime_explanation(counted, values, seed, samples=1000)
            case_records.append(
                {
                    "task": task,
                    "row_id": int(row_id),
                    "method": "LIME",
                    "samples": 1000,
                    "prediction_rows": counted.rows,
                    "prediction_batches": counted.batches,
                    "seconds": time.monotonic() - started,
                    "independent_weighted_mae": evidence["independent_weighted_mae"],
                }
            )
            atomic_json(case, {"signature": signature, "records": case_records, "curves": case_curves})
            atomic_json(case.with_suffix(".sha256.json"), {"sha256": file_hash(case)})
            records.extend(case_records)
            curves.extend(case_curves)
            print(task, row_id, "actual explanation query costs saved", flush=True)
        pd.DataFrame(records).to_parquet(out / "measured_prediction_costs.parquet", index=False)
        pd.DataFrame(curves).to_parquet(out / "stability_budget_curve.parquet", index=False)
        atomic_json(
            out / "manifest.json",
            {
                "at": now(),
                "source_hash": source,
                "model_id": model.id,
                "model_checksum": model.checksum,
                "split": "D_tune",
                "cases": len(sample),
                "threads": threads,
                "instrumentation": "counts actual calibrated-pipeline probability input rows and invocations; includes target/additivity checks and independent LIME audit",
                "files": {p.name: file_hash(p) for p in out.glob("*.parquet")},
                "test_access": False,
            },
        )
    del limits


if __name__ == "__main__":
    main()
