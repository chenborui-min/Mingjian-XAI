import numpy as np
import pandas as pd
import pytest
from conftest import synthetic_credit
from mingjian.common import DomainError, digest
from mingjian.data import load_frame, split_frame, validate_input


def test_partition_roles_cover_data_without_overlap(dataset):
    frame = load_frame(dataset)
    assert len(frame) == dataset.profile["rows"]
    assert set(frame.split) == {"D_fit", "D_tune", "D_cal", "D_threshold", "D_rank", "D_gate", "D_test"}
    assert all(part.target.nunique() == 2 for _, part in frame.groupby("split"))
    assert frame.row_id.is_unique
    assert not dataset.profile["test_unsealed"]


def test_duplicate_groups_never_cross_credit_partitions():
    frame = synthetic_credit(500)
    frame = pd.concat([frame, frame.iloc[:20]], ignore_index=True)
    split, audit = split_frame(frame, "credit")
    groups = pd.util.hash_pandas_object(frame.drop(columns="target"), index=False)
    assert pd.DataFrame({"g": groups, "s": split}).groupby("g").s.nunique().max() == 1
    assert audit["duplicate_rows"] == 20


def test_chronological_partition_order_preserved():
    frame = synthetic_credit(600)
    split, _ = split_frame(frame, "bank")
    names = ["D_fit", "D_tune", "D_cal", "D_threshold", "D_rank", "D_gate", "D_test"]
    positions = [np.where(split == name)[0] for name in names]
    assert all(a.max() < b.min() for a, b in zip(positions[:-1], positions[1:], strict=True))


def test_audit_attributes_and_id_not_model_features(dataset):
    assert not set(dataset.profile["features"]) & {"SEX", "MARRIAGE", "EDUCATION", "AGE", "row_id", "target"}


def test_validation_accepts_negative_bill_without_silent_rewrite(dataset, sample):
    values = {**sample, "BILL_AMT1": -1500}
    assert validate_input(dataset, values)["BILL_AMT1"] == -1500


@pytest.mark.parametrize(
    "change", [{"AGE": True}, {"LIMIT_BAL": 0}, {"BILL_AMT1": float("nan")}, {"PAY_0": 99}, {"unknown": 1}]
)
def test_invalid_inputs_are_explicit(dataset, sample, change):
    with pytest.raises(DomainError) as result:
        validate_input(dataset, {**sample, **change})
    assert result.value.code == "input_validation"


def test_missing_fields_not_imputed_silently(dataset, sample):
    values = dict(sample)
    values.pop("PAY_0")
    with pytest.raises(DomainError):
        validate_input(dataset, values)


def test_semantic_hash_is_order_independent():
    assert digest({"x": 1, "y": 2}) == digest({"y": 2, "x": 1})


@pytest.mark.parametrize("column,value", [("SEX", 8), ("EDUCATION", 99), ("BILL_AMT1", 12.5)])
def test_csv_rejects_illegal_categories_and_fractional_currency(project, column, value):
    from mingjian.data import import_csv

    frame = synthetic_credit(600)
    frame[column] = frame[column].astype(float)
    frame.loc[0, column] = value
    with pytest.raises(DomainError):
        import_csv(frame.drop(columns="row_id", errors="ignore").to_csv(index=False).encode("utf-8"))


def test_single_class_dataset_cannot_enter_training_registry(project):
    from mingjian.data import register_frame

    frame = synthetic_credit(600)
    frame["target"] = 0
    with pytest.raises(DomainError) as error:
        register_frame(frame, "credit", {"synthetic": True})
    assert error.value.code == "insufficient_data"


def test_processed_file_change_invalidates_cached_data(project, dataset):
    from mingjian.common import atomic_bytes
    from mingjian.data import load_frame

    load_frame(dataset)
    path = project / dataset.path
    original = path.read_bytes()
    try:
        atomic_bytes(path, b"changed after cache warmup")
        with pytest.raises(DomainError) as error:
            load_frame(dataset)
        assert error.value.code == "dataset_integrity"
    finally:
        atomic_bytes(path, original)


def test_custom_import_does_not_inherit_official_citation_or_license(project):
    import hashlib

    from mingjian.data import import_csv

    content = (
        synthetic_credit(600).drop(columns="row_id", errors="ignore").to_csv(index=False).encode("utf-8")
    )
    imported = import_csv(content)
    profile = imported.profile
    assert profile["source"] == "user CSV"
    assert profile["citation"] == profile["url"] == ""
    assert profile["license"] == "用户提供，未核验"
    assert profile["period"] == "未提供记录时期"
    assert profile["synthetic"] is None
    assert profile["source_sha256"] == hashlib.sha256(content).hexdigest()
    assert profile["positive_label"] == "下期违约" and profile["rows"] == 600
