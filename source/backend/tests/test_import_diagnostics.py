import pandas as pd
from conftest import synthetic_credit
from mingjian.db import Dataset, transaction
from mingjian.import_diagnostics import rejected_csv_details
from sqlalchemy import func, select


def test_rejected_csv_reports_multiple_exact_cells_and_registers_nothing(client):
    frame = synthetic_credit(600)
    frame["BILL_AMT1"] = frame["BILL_AMT1"].astype(object)
    frame.loc[16, "BILL_AMT1"] = "broken"
    frame.loc[2, "SEX"] = 8
    with transaction() as session:
        before = session.scalar(select(func.count()).select_from(Dataset))
    response = client.post(
        "/api/v1/datasets/imports",
        files={
            "file": (
                "bad.csv",
                frame.drop(columns="row_id", errors="ignore").to_csv(index=False).encode("utf-8"),
                "text/csv",
            )
        },
    )
    assert response.status_code == 422
    details = response.json()["error"]["details"]
    locations = {(row["line"], row["field"]) for row in details["rows"]}
    assert {(4, "SEX"), (18, "BILL_AMT1")} <= locations
    assert details["total_errors"] == 2 and not details["truncated"]
    with transaction() as session:
        assert session.scalar(select(func.count()).select_from(Dataset)) == before


def test_csv_location_accounts_for_quoted_multiline_and_caps_display():
    frame = pd.DataFrame({"BILL_AMT1": ["broken\nvalue", "bad", "bad"], "target": [0, 1, 0]})
    details = rejected_csv_details(frame.to_csv(index=False).encode(), None, limit=2)
    assert details["rows"][1]["line"] == 3 and details["rows"][1]["record"] == 1
    assert details["total_errors"] == 4 and details["truncated"]


def test_csv_numeric_domain_matches_new_case_input_contract(client):
    frame = synthetic_credit(600)
    frame.loc[0, "LIMIT_BAL"] = 10**13
    response = client.post(
        "/api/v1/datasets/imports",
        files={
            "file": (
                "out-of-domain.csv",
                frame.drop(columns="row_id", errors="ignore").to_csv(index=False).encode(),
                "text/csv",
            )
        },
    )
    assert response.status_code == 422
    details = response.json()["error"]["details"]
    assert details["has_contract_violations"]
    assert any(r["line"] == 2 and r["field"] == "LIMIT_BAL" for r in details["rows"])


def test_successful_upload_preserves_exact_source_bytes_in_hash_named_archive(client, project):
    import hashlib

    content = (
        synthetic_credit(613).drop(columns="row_id", errors="ignore").to_csv(index=False).encode("utf-8-sig")
    )
    response = client.post("/api/v1/datasets/imports", files={"file": ("../source.csv", content, "text/csv")})
    assert response.status_code == 201
    checksum = hashlib.sha256(content).hexdigest()
    assert (project / "data/raw/uploads" / (checksum + ".csv")).read_bytes() == content
    with transaction() as session:
        assert session.get(Dataset, response.json()["id"]).profile["source_sha256"] == checksum
