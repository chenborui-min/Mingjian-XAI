from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from mingjian.common import DomainError, atomic_bytes
from mingjian.counterfactual import pareto_indices, search, validate_candidate
from mingjian.explain import lime_explanation, native_explanation, probability_shap, tree_shap
from mingjian.models import get_model, load_bundle, publish_model, validate_model


def test_predictions_do_not_depend_on_input_column_order(trained, sample):
    for model in trained.values():
        bundle = load_bundle(model)
        frame = bundle.as_frame(sample)
        assert np.allclose(
            bundle.probability(frame), bundle.probability(frame[frame.columns[::-1]]), atol=1e-10
        )
        assert validate_model(model)["positive_class_verified"]


def test_logistic_native_additivity(trained, sample):
    result = native_explanation(load_bundle(trained["logistic"]), sample)
    assert result["output_space"] == "base_log_odds"
    assert result["additivity_residual"] < 1e-5


def test_tree_path_follows_actual_branch_conditions(trained, sample):
    bundle = load_bundle(trained["tree"])
    native = native_explanation(bundle, sample)
    tree = bundle.estimator.tree_
    encoded = bundle.encode(bundle.as_frame(sample))[0]
    current = 0
    for node in native["nodes"]:
        assert node["node"] == current
        if not node["leaf"]:
            current = (
                tree.children_left[current]
                if encoded[tree.feature[current]] <= tree.threshold[current]
                else tree.children_right[current]
            )
    assert native["nodes"][-1]["leaf"]


def test_probability_shap_reconstructs_complete_calibrated_pipeline(trained, sample):
    bundle = load_bundle(trained["tree"])
    result = probability_shap(bundle, sample, permutations=2, background_size=8)
    expected = bundle.probability(bundle.as_frame(sample))[0]
    actual = result["base_value"] + sum(v["contribution"] for v in result["contributions"])
    assert abs(actual - expected) < 1e-4
    assert result["output_space"] == "calibrated_probability"


def test_tree_shap_is_explicitly_not_extra_calibration(trained, sample):
    bundle = load_bundle(trained["tree"])
    result = tree_shap(bundle, sample)
    assert result["output_space"] == "base_probability"
    assert result["additivity_residual"] < 1e-5


def test_lime_independent_neighbour_evaluation_is_finite(trained, sample):
    result = lime_explanation(load_bundle(trained["tree"]), sample, samples=300)
    assert result["evaluation_n"] > 0
    assert np.isfinite(result["independent_weighted_mae"])
    assert result["output_space"] == "local_surrogate_of_calibrated_probability"


def test_artifact_corruption_is_detected(project, trained):
    model = trained["tree"]
    path = project / model.path
    original = path.read_bytes()
    try:
        atomic_bytes(path, b"corrupted")
        with pytest.raises(DomainError, match="完整性"):
            load_bundle(model)
    finally:
        atomic_bytes(path, original)
    assert load_bundle(model).model_id == model.id


def test_publishing_preserves_old_immutable_package(trained):
    original = get_model(trained["tree"].id)
    release1 = publish_model(original.id, None)
    publish_model(trained["logistic"].id, None)
    release2 = publish_model(original.id, None)
    assert release1.id != release2.id
    assert get_model(original.id).checksum == original.checksum


def toy_bundle():
    reference = pd.DataFrame({"a": [0, 0, 1, 1], "b": [0, 1, 0, 1]})
    return SimpleNamespace(
        features=["a", "b"],
        fields=[
            {"key": key, "label": key, "type": "category", "values": [0, 1], "locked": False}
            for key in ["a", "b"]
        ],
        reference=reference,
        threshold=0.5,
        task="toy",
        model_id="enumerable-toy",
        as_frame=lambda values: pd.DataFrame([values]),
        probability=lambda frame: (frame.a.to_numpy() + frame.b.to_numpy()) / 2,
    )


def test_counterfactual_matches_enumerated_toy_optimum():
    bundle = toy_bundle()
    result = search(
        bundle,
        {"a": 0, "b": 0},
        locked=["b"],
        count=1,
        budget=400,
        max_changes=1,
        margin=0,
        robust=False,
        support=False,
    )
    feasible = [(a, b) for a in [0, 1] for b in [0, 1] if b == 0 and (a + b) / 2 >= 0.5]
    optimum = min(abs(a) + abs(b) for a, b in feasible)
    assert result["candidates"][0]["distance"] == optimum
    assert result["candidates"][0]["values"] == {"a": 1, "b": 0}
    assert result["generation_calls"] <= 400


def test_locked_all_and_action_mode_have_different_outcomes():
    bundle = toy_bundle()
    assert search(bundle, {"a": 0, "b": 0}, locked=["a", "b"])["status"] == "constraint_conflict"
    assert search(bundle, {"a": 0, "b": 0}, mode="action")["status"] == "no_actionable_features"


def test_independent_constraint_validator_catches_locked_change():
    reasons = validate_candidate(
        np.array([1.0, 1.0]), np.array([0.0, 0.0]), [0], np.zeros(2), np.ones(2), {0, 1}, 1
    )
    assert "locked_field" in reasons and "too_many_changes" in reasons


def test_pareto_front_keeps_tradeoffs_and_rejects_dominated_points():
    points = np.array([[1, 3], [2, 2], [3, 1], [3, 3]])
    assert pareto_indices(points) == [0, 1, 2]
