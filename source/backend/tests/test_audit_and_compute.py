from types import SimpleNamespace

import joblib
import numpy as np
import pandas as pd
import pytest
from mingjian.common import DomainError
from mingjian.compute import training_device
from mingjian.config import settings
from mingjian.counterfactual import search
from mingjian.version_audit import AuditVersion, freeze_audit_versions


def test_explicit_cuda_requirement_never_silently_uses_cpu(project, monkeypatch):
    import torch

    monkeypatch.setattr(settings(), "training_device", "cuda")
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    with pytest.raises(DomainError, match="CUDA"):
        training_device("ft_transformer")
    assert training_device("logistic") == "cpu"


def test_refit_audit_does_not_feed_back_or_change_policy_threshold():
    original = SimpleNamespace(
        features=["a"],
        fields=[{"key": "a", "label": "a", "type": "number", "integer": True}],
        reference=pd.DataFrame({"a": [0, 1, 2, 3]}),
        threshold=0.5,
        model_id="main",
        task="toy",
        as_frame=lambda values: pd.DataFrame([values]),
        probability=lambda frame: frame.a.to_numpy() / 4,
    )
    weak = SimpleNamespace(as_frame=original.as_frame, probability=lambda frame: np.repeat(0.4, len(frame)))
    audit = AuditVersion("independent", "hash", 29, 0.2, weak)
    args = dict(count=1, budget=400, margin=0, seed=17, robust=False, support=False)
    before = search(original, {"a": 0}, **args)
    after = search(original, {"a": 0}, audit_models=[audit], **args)
    assert before["candidates"][0]["values"] == after["candidates"][0]["values"]
    assert before["generation_calls"] == after["generation_calls"]
    check = after["candidates"][0]["model_audit"][0]
    assert check["threshold"] == 0.5 and not check["margin_valid"]
    assert check["separate_policy_shift_margin_valid"]
    assert after["candidates"][0]["model_update_validity"] == 0
    assert check["checksum"] == "hash"
    trace = after["selection_trace"]
    assert after["selection_trace_scope"]["shortlist_count"] == len(trace)
    assert all(row["selection_status"] != "awaiting_screening" for row in trace)
    selected = [r for r in trace if r["selected_before_independent_audit"]]
    assert [r["candidate_id"] for r in selected] == [
        r["candidate_id"] for r in before["selection_trace"] if r["selected_before_independent_audit"]
    ]
    assert selected[0]["post_audit_status"] == "returned"
    assert selected[0]["candidate_id"] == after["candidates"][0]["candidate_id"]
    assert any(row["selection_status"] == "pareto_dominated" for row in trace)


def test_refit_registry_excludes_main_seed_and_other_family(trained):
    assert freeze_audit_versions(trained["tree"]) == []


def test_fractional_integer_bounds_preserve_singleton_in_both_audits():
    bundle = SimpleNamespace(
        features=["a"],
        fields=[{"key": "a", "label": "a", "type": "number", "integer": True}],
        reference=pd.DataFrame({"a": [-10000, 0, 1, 10000]}),
        threshold=0.4,
        model_id="singleton-integer-audit",
        task="toy",
        as_frame=lambda values: pd.DataFrame([values]),
        probability=lambda frame: np.clip(frame.a.to_numpy() / 2, 0, 1),
    )
    result = search(
        bundle,
        {"a": 0},
        permitted_ranges={"a": [0.2, 1.2]},
        max_changes=1,
        count=1,
        budget=400,
        seconds=3,
        margin=0,
        seed=17,
    )
    assert result["status"] == "success"
    candidate = result["candidates"][0]
    assert candidate["values"]["a"] == 1
    assert candidate["screening_input_validity"] == candidate["input_stress_validity"] == 1
    assert all(row["probability"] == 0.5 and row["margin_valid"] for row in candidate["input_audit"])


def test_ft_cpu_package_roundtrip_and_fixed_refit_epochs(tmp_path):
    from mingjian.deep import FTClassifier

    rng = np.random.default_rng(17)
    x = rng.normal(size=(128, 3)).astype(np.float32)
    y = (x[:, 0] > 0).astype(int)
    model = FTClassifier([[0], [1, 2]], 17, epochs=2, width=8, device="cpu").fit(x, y)
    expected = model.predict_proba(x)
    file = tmp_path / "ft.joblib"
    joblib.dump(model, file)
    restored = joblib.load(file)
    assert len(model.history) == 2
    assert next(restored.model.parameters()).device.type == "cpu"
    np.testing.assert_allclose(restored.predict_proba(x), expected, atol=1e-7)
    assert np.allclose(expected.sum(axis=1), 1)


def test_dice_receives_the_same_margin_target_and_numeric_ranges(monkeypatch):
    import dice_ml

    bundle = SimpleNamespace(
        features=["a"],
        fields=[{"key": "a", "label": "a", "type": "number", "integer": True}],
        reference=pd.DataFrame({"a": [0, 1, 2, 3]}),
        threshold=0.5,
        model_id="dice-target-toy",
        task="toy",
        as_frame=lambda values: pd.DataFrame([values]),
        probability=lambda frame: frame.a.to_numpy() / 4,
    )
    captured = {}

    def fake_dice(data, model, method):
        def generate(query, **options):
            captured.update(options)
            captured["mapped_at_original_tau"] = model.model.predict_proba(pd.DataFrame({"a": [2]}))[0, 1]
            return SimpleNamespace(
                cf_examples_list=[SimpleNamespace(final_cfs_df=pd.DataFrame({"a": [3], "outcome": [1]}))]
            )

        return SimpleNamespace(generate_counterfactuals=generate)

    monkeypatch.setattr(dice_ml, "Dice", fake_dice)
    result = search(
        bundle,
        {"a": 0},
        method="dice_random",
        count=1,
        budget=400,
        margin=0.15,
        robust=False,
        support=False,
        permitted_ranges={"a": [0, 3]},
    )
    assert captured["mapped_at_original_tau"] < 0.5
    assert captured["permitted_range"] == {"a": [0, 3]}
    assert result["candidates"][0]["probability"] >= 0.65


def test_integer_range_contradiction_is_rejected_before_search():
    bundle = SimpleNamespace(
        features=["a"],
        fields=[{"key": "a", "label": "a", "type": "number", "integer": True}],
        reference=pd.DataFrame({"a": [0, 1, 2]}),
        threshold=0.5,
        model_id="range-toy",
        task="toy",
        as_frame=lambda values: pd.DataFrame([values]),
        probability=lambda frame: frame.a.to_numpy() / 3,
    )
    with pytest.raises(DomainError, match="整数"):
        search(bundle, {"a": 0}, permitted_ranges={"a": [0.2, 0.8]})
