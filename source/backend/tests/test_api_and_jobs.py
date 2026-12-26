import hashlib
import io
import json
import zipfile

from mingjian.common import digest
from mingjian.db import Case, Evidence, Job, Outbox, transaction
from mingjian.jobs import cancel_job, recover_stale, run_job
from sqlalchemy import select, update


def test_health_and_request_identifier(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.headers["x-request-id"]
    from mingjian.config import settings

    assert response.json()["database"] == (
        "sqlite_local" if settings().resolved_database_url.startswith("sqlite") else "postgresql"
    )


def test_csrf_is_enforced(client, case, trained):
    response = client.post(
        "/api/v1/predictions",
        json={"case_id": case["id"], "model_id": trained["tree"].id},
        headers={"x-csrf-token": "wrong"},
    )
    assert response.status_code == 403 and response.json()["error"]["code"] == "csrf_rejected"


def test_analyst_cannot_train_or_read_others_case(analyst, case, dataset):
    assert (
        analyst.post("/api/v1/training", json={"dataset_id": dataset.id, "families": ["tree"]}).status_code
        == 403
    )
    assert analyst.get("/api/v1/cases/" + case["id"]).status_code == 403


def test_final_test_browser_remains_sealed(client, dataset):
    response = client.get(f"/api/v1/datasets/{dataset.id}/records?split=D_test")
    assert response.status_code == 403 and response.json()["error"]["code"] == "test_sealed"


def test_prediction_is_idempotent_for_immutable_case_model(client, prediction):
    repeated = client.post(
        "/api/v1/predictions", json={"case_id": prediction["case_id"], "model_id": prediction["model_id"]}
    )
    assert repeated.json()["id"] == prediction["id"]


def test_snapshot_and_old_model_replay_are_real(client, prediction, trained):
    client.post("/api/v1/models/" + trained["logistic"].id + "/publish", json={})
    response = client.post(
        f"/api/v1/cases/{prediction['case_id']}/replay", json={"prediction_id": prediction["id"]}
    )
    assert response.status_code == 200, response.text
    assert response.json()["matches"] and response.json()["model_id"] == prediction["model_id"]
    trace = client.get(f"/api/v1/cases/{prediction['case_id']}/trace").json()
    assert trace["input_integrity"] and all(p["integrity"] for p in trace["predictions"])


def test_same_key_different_payload_is_rejected(client, prediction):
    headers = {"Idempotency-Key": "same-test-key"}
    one = client.post("/api/v1/explanations", json={"prediction_id": prediction["id"]}, headers=headers)
    two = client.post("/api/v1/explanations", json={"prediction_id": prediction["id"]}, headers=headers)
    assert one.status_code == 202 and one.json()["id"] == two.json()["id"]
    different = client.post(
        "/api/v1/explanations", json={"prediction_id": prediction["id"], "seed": 99}, headers=headers
    )
    assert different.status_code == 409
    cancel_job(one.json()["id"])


def test_outbox_is_created_in_same_transaction(client, prediction):
    response = client.post("/api/v1/explanations", json={"prediction_id": prediction["id"]})
    with transaction() as session:
        assert session.scalar(select(Outbox).where(Outbox.job_id == response.json()["id"]))
    cancel_job(response.json()["id"])


def test_cancelled_job_cannot_be_claimed(client, prediction):
    response = client.post("/api/v1/explanations", json={"prediction_id": prediction["id"]})
    job_id = response.json()["id"]
    cancel_job(job_id)
    assert run_job(job_id) is False
    assert client.get("/api/v1/jobs/" + job_id).json()["state"] == "cancelled"


def test_stale_worker_is_visible_as_interrupted(client, prediction):
    response = client.post("/api/v1/explanations", json={"prediction_id": prediction["id"]})
    job_id = response.json()["id"]
    with transaction() as session:
        session.execute(update(Job).where(Job.id == job_id).values(state="running", heartbeat=1))
    recover_stale()
    assert client.get("/api/v1/jobs/" + job_id).json()["state"] == "interrupted"


def test_real_explanation_cache_and_evidence_binding(client, prediction):
    first = client.post("/api/v1/explanations", json={"prediction_id": prediction["id"]}).json()
    assert run_job(first["id"])
    result = client.get("/api/v1/jobs/" + first["id"]).json()
    assert result["state"] == "succeeded", result.get("error")
    second = client.post("/api/v1/explanations", json={"prediction_id": prediction["id"]}).json()
    assert run_job(second["id"])
    cached = client.get("/api/v1/jobs/" + second["id"]).json()
    assert cached["result"]["cache"]["hit"] is True
    assert cached["result"]["model_id"] == prediction["model_id"]
    assert cached["result"]["probability_shap"]["additivity_residual"] < 1e-4
    assert run_job(second["id"]) is False
    with transaction() as session:
        records = session.scalars(select(Evidence).where(Evidence.job_id == second["id"])).all()
        assert len(records) == 1 and digest(records[0].result) == records[0].checksum


def test_revision_conflict_does_not_overwrite_review(client, prediction):
    case_id = prediction["case_id"]
    revision = client.get("/api/v1/cases/" + case_id).json()["revision"]
    body = {
        "prediction_id": prediction["id"],
        "decision": "reviewed",
        "comment": "Synthetic test: reviewed actual path",
        "expected_revision": revision,
    }
    assert client.post(f"/api/v1/cases/{case_id}/reviews", json=body).status_code == 201
    assert client.post(f"/api/v1/cases/{case_id}/reviews", json=body).status_code == 409
    assert len(client.get("/api/v1/cases/" + case_id).json()["reviews"]) == 1


def test_export_escapes_html_and_has_valid_hashes(client, prediction):
    attack = '<img src=x onerror="alert(1)"><script>example</script>'
    with transaction() as session:
        session.get(Case, prediction["case_id"]).title = attack
    task = client.post("/api/v1/exports", json={"case_id": prediction["case_id"]}).json()
    run_job(task["id"])
    response = client.get(f"/api/v1/exports/{task['id']}/download")
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        for name, record in manifest["files"].items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == record["sha256"]
        snapshot = json.loads(archive.read("case_snapshot.json"))
        assert snapshot["predictions"][0]["sha256"] == digest(snapshot["predictions"][0]["snapshot"])
        html = archive.read("case_evidence.html").decode("utf-8")
        assert attack not in html and "&lt;script&gt;example&lt;/script&gt;" in html


def test_concurrent_deliveries_claim_exactly_once(client, prediction):
    from concurrent.futures import ThreadPoolExecutor

    task = client.post("/api/v1/exports", json={"case_id": prediction["case_id"]}).json()
    with ThreadPoolExecutor(max_workers=8) as pool:
        claimed = list(pool.map(run_job, [task["id"]] * 8))
    assert sum(claimed) == 1
    assert client.get("/api/v1/jobs/" + task["id"]).json()["state"] == "succeeded"


def test_csv_template_contains_only_schema(client, dataset):
    response = client.get(f"/api/v1/datasets/{dataset.id}/template")
    assert response.status_code == 200
    assert response.content.decode("utf-8-sig").splitlines() == [
        ",".join([*[f["key"] for f in dataset.profile["fields"]], "target"])
    ]


def test_duplicate_supervisor_cannot_interrupt_another_attempt(client, prediction, monkeypatch):
    from mingjian.jobs import execute_isolated

    task = client.post("/api/v1/explanations", json={"prediction_id": prediction["id"]}).json()
    with transaction() as session:
        session.execute(
            update(Job).where(Job.id == task["id"]).values(state="running", attempt_id="other-owner")
        )

    class FinishedDuplicate:
        def __init__(self, *args, **kwargs):
            pass

        def poll(self):
            return 0

    monkeypatch.setattr("mingjian.jobs.subprocess.Popen", FinishedDuplicate)
    execute_isolated(task["id"])
    with transaction() as session:
        job = session.get(Job, task["id"])
        assert job.state == "running" and job.attempt_id == "other-owner"
        job.state = "cancelled"


def test_formal_evaluation_requires_frozen_protocol(client, trained):
    response = client.post(
        "/api/v1/experiments", json={"model_id": trained["tree"].id, "suite": "final_evaluation"}
    )
    assert response.status_code == 409


def test_unknown_api_is_json_not_spa_html(client):
    response = client.get("/api/v1/not-a-route")
    assert response.status_code == 404 and response.json()["error"]["code"] == "not_found"


def test_cancelling_running_task_terminates_owned_compute_process(client, dataset):
    import time
    from concurrent.futures import ThreadPoolExecutor

    from mingjian.jobs import execute_isolated

    task = client.post("/api/v1/training", json={"dataset_id": dataset.id, "families": ["tabnet"]}).json()
    with ThreadPoolExecutor(max_workers=1) as pool:
        computation = pool.submit(execute_isolated, task["id"], 60)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            with transaction() as session:
                state = session.get(Job, task["id"]).state
            if state == "running":
                break
            time.sleep(0.05)
        assert state == "running", "A real owned child must claim the task before cancellation"
        cancel_job(task["id"])
        computation.result(timeout=20)
    with transaction() as session:
        cancelled = session.get(Job, task["id"])
        assert cancelled.state == "cancelled" and cancelled.finished_at


def test_lost_broker_message_is_redelivered_without_restarting_running_work(client, prediction):
    import time

    from mingjian.db import Outbox
    from mingjian.jobs import reconcile_outbox

    task = client.post("/api/v1/explanations", json={"prediction_id": prediction["id"]}).json()
    with transaction() as session:
        intent = session.scalar(select(Outbox).where(Outbox.job_id == task["id"]))
        intent.delivered, intent.delivered_at = True, time.time() - 500
    assert reconcile_outbox() >= 1
    with transaction() as session:
        intent = session.scalar(select(Outbox).where(Outbox.job_id == task["id"]))
        assert not intent.delivered
        intent.delivered, intent.delivered_at = True, time.time() - 500
        session.get(Job, task["id"]).state = "running"
    reconcile_outbox()
    with transaction() as session:
        intent = session.scalar(select(Outbox).where(Outbox.job_id == task["id"]))
        assert intent.delivered
        session.get(Job, task["id"]).state = "cancelled"


def test_explanation_failure_explicitly_requires_review(client, prediction, monkeypatch):
    from mingjian.db import AuditEvent, Case

    job = client.post("/api/v1/explanations", json={"prediction_id": prediction["id"], "refresh": True}).json()
    monkeypatch.setattr(
        "mingjian.explain.explain",
        lambda *a, **kw: (_ for _ in ()).throw(ValueError("injected explanation error")),
    )
    run_job(job["id"])
    with transaction() as session:
        assert session.get(Job, job["id"]).state == "failed"
        assert session.get(Case, prediction["case_id"]).state == "review_required"
        assert session.scalar(
            select(AuditEvent).where(
                AuditEvent.case_id == prediction["case_id"],
                AuditEvent.kind == "explanation.failed_review_required",
            )
        )
