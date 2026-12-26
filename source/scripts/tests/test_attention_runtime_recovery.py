"""Protect original research artifacts when the numerical rerun is staged."""

import importlib.util
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from uuid import NAMESPACE_URL, uuid5

import pytest


@pytest.fixture
def recovery(tmp_path, monkeypatch):
    import mingjian.db
    import mingjian.experiments
    import mingjian.study

    path = Path(__file__).resolve().parents[1] / "recover_attention_runtime.py"
    spec = importlib.util.spec_from_file_location("recovery_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ROOT = tmp_path
    module.STUDY = tmp_path / "artifacts/studies/mingjian-2026-v1"
    module.STATE = tmp_path / ".runtime/recovery.json"
    module.ARCHIVE = module.STUDY / "recovery-attention-runtime"
    config = {
        "datasets": ["credit", "bank"],
        "seeds": [17, 29, 43, 71, 101],
        "families": ["logistic", "tree", "ebm", "xgboost", "tabnet", "ft_transformer"],
    }
    frozen = {
        "study_id": "mingjian-2026-v1",
        "source_hash": module.FROZEN_SOURCE,
        "config": config,
        "selected_families": {"credit": "xgboost", "bank": "tabnet"},
        "models": {},
    }
    primary, attention, records = {}, {}, {}
    for task in config["datasets"]:
        for seed in config["seeds"]:
            for family in config["families"]:
                key = f"{task}/{family}/{seed}/final_evaluation/equal_calls"
                primary[key] = {"experiment_id": key, "path": "retained/" + key}
            key = f"{task}/{frozen['selected_families'][task]}/{seed}"
            for suite, regime in (
                ("review", "equal_calls"),
                ("explanation", "equal_calls"),
                ("counterfactual", "equal_calls"),
                ("counterfactual", "equal_time"),
            ):
                primary[f"{key}/{suite}/{regime}"] = {"path": "retained/" + key + "/" + suite + regime}
            model_id = f"model-{task}-{seed}"
            frozen["models"][f"{task}/tabnet/{seed}"] = {"id": model_id}
            identity = str(
                uuid5(NAMESPACE_URL, f"mingjian/mingjian-2026-v1/{model_id}/attention/{seed}/equal_calls")
            )
            attention[f"{task}/tabnet/{seed}/attention/equal_calls"] = identity
            folder = tmp_path / "artifacts/experiments" / identity
            module.write(
                folder / "protocol.json", {"suite": "attention", "source_hash": module.FROZEN_SOURCE}
            )
            module.write(folder / "cases/original.json", {"case": task + str(seed), "original": True})
            records[identity] = SimpleNamespace(
                id=identity, status="completed" if seed != 43 else "failed", summary={"original": True}
            )
    old = {**primary, **{k: {"experiment_id": v} for k, v in attention.items() if "/43/" not in k}}
    module.write(module.STUDY / "final-state.json", {"runs": old})
    module.write(module.STUDY / "final-execution.json", {"finished_at": "original", "failures": ["bank/43"]})
    monkeypatch.setattr(mingjian.study, "load_frozen_study", lambda _: frozen)
    monkeypatch.setattr(mingjian.experiments, "source_fingerprint", lambda: module.FROZEN_SOURCE)

    @contextmanager
    def transaction():
        yield SimpleNamespace(get=lambda _kind, identity: records.get(identity))

    monkeypatch.setattr(mingjian.db, "transaction", transaction)
    return module, primary, attention, records


def test_preserves_primary_runs_and_archives_all_original_attention(recovery):
    module, primary, attention, records = recovery
    state = {}
    module.archive_attention(state)
    assert module.read(module.STUDY / "final-state.json")["runs"] == primary
    assert state["archived"] and state["retained_non_attention_runs"] == 100
    saved = module.read(module.ARCHIVE / "original-experiment-records.json")
    assert len(saved) == 10 and sum(row["status"] == "failed" for row in saved) == 2
    for identity in attention.values():
        assert not (module.ROOT / "artifacts/experiments" / identity).exists()
        assert module.read(module.ARCHIVE / "experiments" / identity / "cases/original.json")["original"]
        assert records[identity].status == "failed"
    assert all(
        module.checksum(module.ROOT / name) == digest for name, digest in state["archive_files"].items()
    )
    # Recovering a process interrupted after moves must not overwrite the backup.
    original_backup = (module.ARCHIVE / "original-experiment-records.json").read_bytes()
    module.archive_attention({})
    assert (module.ARCHIVE / "original-experiment-records.json").read_bytes() == original_backup
    assert module.read(module.STUDY / "final-state.json")["runs"] == primary


def test_missing_primary_run_refuses_all_moves(recovery):
    module, primary, attention, records = recovery
    path = module.STUDY / "final-state.json"
    original = module.read(path)
    original["runs"].pop(next(iter(primary)))
    module.write(path, original)
    before = path.read_bytes()
    with pytest.raises(RuntimeError, match="100 original non-attention"):
        module.archive_attention({})
    assert path.read_bytes() == before and not module.ARCHIVE.exists()
    assert all((module.ROOT / "artifacts/experiments" / identity).exists() for identity in attention.values())
    assert sum(record.status == "completed" for record in records.values()) == 8


def test_preflight_rejects_wrong_source_before_moving_any_directory(recovery):
    module, _, attention, _ = recovery
    identity = list(attention.values())[-1]
    module.write(
        module.ROOT / "artifacts/experiments" / identity / "protocol.json",
        {"suite": "attention", "source_hash": "different"},
    )
    with pytest.raises(RuntimeError, match="different experiment"):
        module.archive_attention({})
    assert not module.ARCHIVE.exists()
    assert all((module.ROOT / "artifacts/experiments" / identity).exists() for identity in attention.values())
