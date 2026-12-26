"""Measure CPU/CUDA feasibility on D_gate without changing frozen predictors."""

import argparse
import copy
import os
import time
from datetime import UTC, datetime
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=12)
    args = parser.parse_args()
    if args.repeats < 5:
        parser.error("At least five measured repetitions are required")
    for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS"):
        os.environ[key] = "4"
    os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
    import numpy as np
    import torch
    from mingjian.common import atomic_json
    from mingjian.data import get_dataset, load_frame
    from mingjian.experiments import source_fingerprint
    from mingjian.models import get_model, load_bundle
    from mingjian.study import load_frozen_study
    from threadpoolctl import threadpool_limits

    root = Path(__file__).resolve().parents[1]
    frozen = load_frozen_study("mingjian-2026-v1")
    assert source_fingerprint() == frozen["source_hash"]
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is unavailable; do not label a CPU run as GPU accelerated")
    torch.set_num_threads(4)
    torch.set_float32_matmul_precision("highest")
    torch.use_deterministic_algorithms(True)
    torch.backends.cudnn.benchmark = False
    limits = threadpool_limits(4)
    torch.cuda.reset_peak_memory_stats()
    records = []
    output_path = root / ".runtime/verification/inference-device-feasibility.json"
    report = {
        "started_at": datetime.now(UTC).isoformat(),
        "kind": "engineering_feasibility_only_not_a_confirmatory_result",
        "source_hash": frozen["source_hash"],
        "split": "D_gate",
        "test_data_used": False,
        "labels_examined": False,
        "frozen_model_files_modified": False,
        "formal_execution_device_changed": False,
        "gpu": torch.cuda.get_device_name(),
        "torch_version": torch.__version__,
        "cuda_runtime": torch.version.cuda,
        "cpu_threads": 4,
        "warmup_calls_per_device_and_batch": 3,
        "measured_calls_per_device_and_batch": args.repeats,
        "includes": "original dataframe preprocessing, device transfer, inference, CPU calibration, output transfer",
        "load_scope": "other formal CPU jobs and desktop GPU work may be active; resources are not isolated",
        "records": records,
        "complete": False,
    }
    for task in frozen["config"]["datasets"]:
        for family in ("tabnet", "ft_transformer"):
            model = get_model(frozen["models"][f"{task}/{family}/17"]["id"])
            cpu = load_bundle(model)
            gpu = copy.deepcopy(cpu)
            if family == "tabnet":
                gpu.estimator.network.to("cuda")
                for module in gpu.estimator.network.modules():
                    for name, value in vars(module).copy().items():
                        if torch.is_tensor(value):
                            setattr(module, name, value.to("cuda"))
                gpu.estimator.device = torch.device("cuda")
                gpu.estimator.device_name = "cuda"
                network = gpu.estimator.network
            else:
                gpu.estimator.model.to("cuda")
                network = gpu.estimator.model
            assert next(network.parameters()).device.type == "cuda"
            frame = load_frame(get_dataset(model.dataset_id))
            gate = frame.loc[frame.split == "D_gate", cpu.features].reset_index(drop=True)
            for batch in (1, 32, 512, 2048):
                values = gate.iloc[np.arange(batch) % len(gate)].copy()
                device_results, predictions = {}, {}
                for device, bundle in (("cpu", cpu), ("cuda", gpu)):
                    for _ in range(3):
                        bundle.probability(values)
                    torch.cuda.synchronize()
                    elapsed = []
                    for _ in range(args.repeats):
                        torch.cuda.synchronize()
                        started = time.perf_counter()
                        probability = bundle.probability(values)
                        torch.cuda.synchronize()
                        elapsed.append((time.perf_counter() - started) * 1000)
                    predictions[device] = probability
                    device_results[device] = {
                        "milliseconds": elapsed,
                        "median_ms": float(np.median(elapsed)),
                        "empirical_p95_ms": float(np.quantile(elapsed, 0.95)),
                    }
                difference = np.abs(predictions["cpu"] - predictions["cuda"])
                records.append(
                    {
                        "dataset": task,
                        "family": family,
                        "seed": 17,
                        "model_id": model.id,
                        "model_checksum": model.checksum,
                        "batch_rows": batch,
                        "unique_source_rows": min(batch, len(gate)),
                        "repeated_rows_to_reach_batch_size": batch > len(gate),
                        "devices": device_results,
                        "median_speedup_cpu_over_cuda": device_results["cpu"]["median_ms"]
                        / device_results["cuda"]["median_ms"],
                        "max_absolute_probability_difference": float(difference.max()),
                        "threshold_disagreements": int(
                            np.sum(
                                (predictions["cpu"] >= cpu.threshold)
                                != (predictions["cuda"] >= gpu.threshold)
                            )
                        ),
                        "within_existing_neural_portability_tolerance_5e_6": bool(difference.max() <= 5e-6),
                    }
                )
                atomic_json(output_path, report)
                print(task, family, "batch", batch, "measured", flush=True)
            cpu_network = cpu.estimator.network if family == "tabnet" else cpu.estimator.model
            assert next(cpu_network.parameters()).device.type == "cpu"
            del gpu, network
            torch.cuda.empty_cache()
    assert source_fingerprint() == frozen["source_hash"]
    report.update(
        complete=True,
        finished_at=datetime.now(UTC).isoformat(),
        peak_process_cuda_allocated_bytes=torch.cuda.max_memory_allocated(),
        peak_process_cuda_reserved_bytes=torch.cuda.max_memory_reserved(),
    )
    atomic_json(output_path, report)
    print("Saved actual device feasibility measurements:", output_path, flush=True)
    del limits


if __name__ == "__main__":
    main()
