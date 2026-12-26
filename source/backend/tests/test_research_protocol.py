import numpy as np
import pytest
from mingjian.common import DomainError
from mingjian.data import load_frame
from mingjian.db import Policy, transaction
from mingjian.evaluation import prediction_intervals, resample_indices
from mingjian.experiments import case_noise, run_suite, selection_metrics, unseal_protocol
from mingjian.models import load_bundle
from mingjian.study import load_frozen_study, select_families, study_folder
from sqlalchemy import select


def test_final_access_requires_a_complete_preregistered_study(dataset, trained):
    with pytest.raises(DomainError, match="冻结"):
        unseal_protocol(trained["tree"], dataset)
    with pytest.raises(DomainError, match="冻结"):
        load_frozen_study("missing-study")
    with pytest.raises(DomainError):
        study_folder("../escape")


def test_family_selection_uses_all_seed_tuning_scores_and_tie_complexity():
    config = {
        "datasets": ["credit"],
        "families": ["logistic", "xgboost"],
        "seeds": [17, 29],
        "selection": {"tie_tolerance": 0.001, "complexity_order": ["logistic", "xgboost"]},
    }
    models = {
        f"credit/{family}/{seed}": {"selection_AP": score}
        for family, seed, score in [
            ("logistic", 17, 0.5),
            ("logistic", 29, 0.6),
            ("xgboost", 17, 0.7),
            ("xgboost", 29, 0.4),
        ]
    }
    choice, _ = select_families(config, models)
    assert choice["credit"] == "logistic"


def test_case_noise_does_not_change_with_batch_order():
    whole = case_noise([1, 4, 9], 17)
    np.testing.assert_array_equal(whole[[2, 0]], case_noise([9, 1], 17))


def test_case_checkpoint_reuses_verified_results_and_rejects_tampering(tmp_path):
    from mingjian.checkpoints import checkpoint_case

    file = tmp_path / "result.json"
    assert checkpoint_case(file, "frozen", lambda: {"score": 0.6}) == {"score": 0.6}
    assert checkpoint_case(file, "frozen", lambda: pytest.fail("Recomputed completed case")) == {"score": 0.6}
    file.write_text('{"score":1}', encoding="utf-8")
    with pytest.raises(DomainError, match="指纹"):
        checkpoint_case(file, "frozen", lambda: None)


def test_crossed_mean_keeps_constant_effect_and_missing_eligibility():
    from mingjian.aggregate import crossed_mean_interval

    panel = np.full((5, 30), 0.2)
    panel[0, :5] = np.nan
    result = crossed_mean_interval(panel, np.arange(1, 31), repeats=50)
    np.testing.assert_allclose(result["crossed_bootstrap_95"], [0.2, 0.2])
    assert len(result["seed_effects"]) == 5
    undefined = crossed_mean_interval(np.empty((5, 0)), np.array([], dtype=int), repeats=50)
    assert undefined["mean_difference"] is None
    assert undefined["observed_by_seed"] == [0] * 5


def test_review_capacity_boundaries_keep_truthful_denominators():
    assert selection_metrics(np.array([]), np.array([]), 0.2)["review_count"] == 0
    one = selection_metrics(np.array([1]), np.array([0.3]), 0.2)
    assert one["review_count"] == 1 and one["retained_error_rate"] is None


def test_block_resampling_retains_contiguous_blocks_and_seed():
    sampled = resample_indices(20, np.random.default_rng(17), 4)
    assert len(sampled) == 20
    for block in sampled.reshape(-1, 4):
        assert np.all(np.diff(block) % 20 == 1)
    result = prediction_intervals([0, 1, 0, 1], [0.1, 0.8, 0.2, 0.9], 0.5, repeats=30)
    assert result["percentile_95"]["average_precision"] == [1, 1]


def test_frozen_review_never_refits_on_final_labels(project, dataset, trained, monkeypatch):
    from mingjian.frozen_review import evaluate_frozen_review
    from sklearn.linear_model import LogisticRegressionCV

    result = run_suite(trained["tree"].id, suite="review", limit=10000)
    with transaction() as session:
        policy = session.scalar(select(Policy).where(Policy.experiment_id == result["experiment_id"]))
    assert policy.manifest["full_development_validation"]
    monkeypatch.setattr(
        LogisticRegressionCV, "fit", lambda *a, **kw: pytest.fail("Final evaluation attempted fitting")
    )
    path = project / "artifacts/frozen-review-unit-test"
    path.mkdir()
    evaluation = load_frame(dataset).query("split == 'D_test'")
    output = evaluate_frozen_review(policy.id, load_bundle(trained["tree"]), dataset, evaluation, path, 17)
    assert output["refitted_on_final"] is False
    assert output["n_evaluation"] == len(evaluation)
    assert len({r["method"] for r in output["operating_points"]}) == 9
    assert output["sorter_sha256"] == policy.checksum


def test_completed_formal_run_resumes_without_duplicate_registration(project, dataset, trained, monkeypatch):
    from mingjian.experiments import source_fingerprint

    # Isolated synthetic unit fixture only: no production protocol or final
    # data are read. This stub isolates deterministic run/checkpoint semantics.
    model = trained["tree"]
    protocol = {
        "study_id": "unit-resume",
        "source_hash": source_fingerprint(),
        "models": {"credit/tree/17": {"id": model.id, "checksum": model.checksum, "dataset_id": dataset.id}},
        "datasets": {"credit": {"checksum": dataset.checksum}},
    }
    monkeypatch.setattr("mingjian.study.load_frozen_study", lambda _: protocol)
    first = run_suite(
        model.id, suite="final_evaluation", profile="research", confirm_protocol=True, study_id="unit-resume"
    )
    second = run_suite(
        model.id, suite="final_evaluation", profile="research", confirm_protocol=True, study_id="unit-resume"
    )
    assert first["experiment_id"] == second["experiment_id"]
    assert first["summary"]["metrics"] == second["summary"]["metrics"]
