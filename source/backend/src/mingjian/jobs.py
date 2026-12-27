import logging
import os
import subprocess
import sys
import threading
import time

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError

from mingjian.common import Cancelled, DomainError, digest, now, plain
from mingjian.config import settings
from mingjian.db import AuditEvent, Case, Evidence, Job, Outbox, Prediction, transaction, uid

log = logging.getLogger(__name__)
TERMINAL = {"succeeded", "failed", "cancelled", "timeout", "interrupted"}


def enqueue(kind: str, actor_id: str, key: str, payload: dict) -> Job:
    signature = digest(payload)
    try:
        with transaction() as session:
            existing = session.scalar(
                select(Job).where(Job.actor_id == actor_id, Job.kind == kind, Job.idempotency_key == key)
            )
            if existing:
                if existing.payload_hash != signature:
                    raise DomainError("idempotency_conflict", "相同幂等键不能用于不同请求", 409)
                return existing
            job = Job(
                kind=kind, actor_id=actor_id, idempotency_key=key, payload=payload, payload_hash=signature
            )
            session.add(job)
            session.flush()
            session.add(Outbox(job_id=job.id))
            return job
    except IntegrityError:
        with transaction() as session:
            existing = session.scalar(
                select(Job).where(Job.actor_id == actor_id, Job.kind == kind, Job.idempotency_key == key)
            )
            if existing and existing.payload_hash == signature:
                return existing
        raise DomainError("idempotency_conflict", "任务请求发生冲突", 409) from None


def cancel_job(job_id: str):
    with transaction() as session:
        job = session.get(Job, job_id)
        if not job:
            raise DomainError("job_not_found", "计算任务不存在", 404)
        if job.state in TERMINAL:
            return
        job.cancel_requested = True
        if job.state == "queued":
            job.state, job.stage, job.finished_at = "cancelled", "已取消", now()
        else:
            job.stage = "正在终止此任务的计算进程"


def run_job(job_id: str, attempt_id: str | None = None) -> bool:
    attempt_id = attempt_id or uid()
    with transaction() as session:
        claimed = session.execute(
            update(Job)
            .where(Job.id == job_id, Job.state == "queued", Job.cancel_requested.is_(False))
            .values(state="running", stage="初始化计算", attempt_id=attempt_id, heartbeat=time.time())
        )
        if claimed.rowcount != 1:
            return False
        job = session.get(Job, job_id)
        kind, payload, actor_id = job.kind, job.payload.copy(), job.actor_id
        outbox = session.scalar(select(Outbox).where(Outbox.job_id == job_id))
        if outbox:
            outbox.delivered = True
    stopped = threading.Event()

    def heartbeat():
        while not stopped.wait(10):
            with transaction() as session:
                session.execute(
                    update(Job)
                    .where(Job.id == job_id, Job.attempt_id == attempt_id, Job.state == "running")
                    .values(heartbeat=time.time())
                )

    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()

    def progress(current, total, stage="计算中"):
        with transaction() as session:
            current_job = session.get(Job, job_id)
            if (
                current_job.cancel_requested
                or current_job.attempt_id != attempt_id
                or current_job.state != "running"
            ):
                raise Cancelled
            current_job.progress = min(0.99, max(0, current / max(total, 1)))
            current_job.stage, current_job.heartbeat = stage, time.time()

    try:
        result = perform(kind, payload, actor_id, progress)
        result = plain(result)
        with transaction() as session:
            current = session.get(Job, job_id)
            if current.attempt_id != attempt_id or current.state != "running":
                return False
            if current.cancel_requested:
                raise Cancelled
            if kind in {"explanation", "counterfactual"}:
                prediction = session.get(Prediction, payload["prediction_id"])
                session.add(
                    Evidence(
                        prediction_id=prediction.id,
                        job_id=job_id,
                        kind=kind,
                        cache_key=result["provenance"]["cache_key"],
                        result=result,
                        checksum=digest(result),
                    )
                )
                session.add(
                    AuditEvent(
                        case_id=prediction.case_id,
                        actor_id=actor_id,
                        kind=f"{kind}.completed",
                        data={
                            "job_id": job_id,
                            "model_id": prediction.model_id,
                            "result_hash": digest(result),
                        },
                    )
                )
                if kind == "explanation" and result["diagnostics"]["reason_codes"]:
                    latest = session.scalar(
                        select(Prediction)
                        .where(Prediction.case_id == prediction.case_id)
                        .order_by(Prediction.created_at.desc())
                        .limit(1)
                    )
                    case = session.get(Case, prediction.case_id)
                    if latest.id == prediction.id and case.state in {"validated", "ready"}:
                        case.state, case.revision = "review_required", case.revision + 1
            current.result, current.state = result, "succeeded"
            current.progress, current.stage, current.finished_at = 1, "计算完成", now()
    except Cancelled:
        with transaction() as session:
            session.execute(
                update(Job)
                .where(Job.id == job_id, Job.attempt_id == attempt_id, Job.state == "running")
                .values(state="cancelled", stage="已取消", finished_at=now())
            )
    except Exception as error:
        log.exception("Job %s (%s) failed", job_id, kind)
        with transaction() as session:
            changed = session.execute(
                update(Job)
                .where(Job.id == job_id, Job.attempt_id == attempt_id, Job.state == "running")
                .values(
                    state="failed",
                    stage="计算失败",
                    finished_at=now(),
                    error={
                        "code": error.code if isinstance(error, DomainError) else "computation_failed",
                        "message": error.message
                        if isinstance(error, DomainError)
                        else "计算失败，详情已记录到本地运行日志",
                    },
                )
            )
            if kind == "explanation" and changed.rowcount == 1:
                prediction = session.get(Prediction, payload["prediction_id"])
                latest = session.scalar(
                    select(Prediction)
                    .where(Prediction.case_id == prediction.case_id)
                    .order_by(Prediction.created_at.desc())
                    .limit(1)
                )
                case = session.get(Case, prediction.case_id)
                if latest.id == prediction.id and case.state in {"validated", "ready"}:
                    case.state, case.revision = "review_required", case.revision + 1
                session.add(
                    AuditEvent(
                        case_id=prediction.case_id,
                        actor_id=actor_id,
                        kind="explanation.failed_review_required",
                        data={
                            "job_id": job_id,
                            "prediction_id": prediction.id,
                            "error_type": type(error).__name__,
                        },
                    )
                )
    finally:
        stopped.set()
        thread.join(timeout=2)
    return True


def perform(kind, payload, actor_id, progress):
    if kind == "download":
        from mingjian.data import download_dataset

        progress(0, 1, "下载并核验官方数据")
        dataset = download_dataset(payload["task"])
        return {"dataset_id": dataset.id, "rows": dataset.profile["rows"]}
    if kind == "training":
        from mingjian.models import train_family

        ids = []
        for family in payload["families"]:
            for seed in payload.get("seeds", [17]):
                model = train_family(
                    payload["dataset_id"], family, seed, payload.get("profile", "development"), progress
                )
                ids.append(model.id)
        return {"model_ids": ids, "profile": payload.get("profile", "development"), "test_unsealed": False}
    if kind in {"explanation", "counterfactual"}:
        from mingjian.experiments import source_fingerprint
        from mingjian.models import get_model, load_bundle
        from mingjian.policies import active_policy

        with transaction() as session:
            prediction = session.get(Prediction, payload["prediction_id"])
            if not prediction:
                raise DomainError("prediction_not_found", "预测快照不存在", 404)
            values = prediction.snapshot["input"]
            model = get_model(prediction.model_id)
            bundle = load_bundle(model)
        policy = active_policy(model.id) if kind == "explanation" else None
        from mingjian.version_audit import audit_manifest, freeze_audit_versions

        audit_versions = freeze_audit_versions(model) if kind == "counterfactual" else []
        signature = digest(
            {
                "parameters": {k: v for k, v in payload.items() if k not in {"prediction_id", "refresh"}},
                "kind": kind,
                "input_hash": prediction.snapshot["input_hash"],
                "model_checksum": model.checksum,
                "model_id": model.id,
                "background_hash": model.manifest["background_hash"],
                "target_class": 1,
                "policy_id": policy.id if policy else None,
                "source_hash": source_fingerprint(),
                "audit_versions": audit_manifest(audit_versions),
            }
        )
        if not payload.get("refresh"):
            with transaction() as session:
                cached = session.scalar(
                    select(Evidence)
                    .where(Evidence.cache_key == signature, Evidence.kind == kind)
                    .order_by(Evidence.created_at)
                    .limit(1)
                )
                if cached:
                    progress(1, 1, "版本一致的缓存证据已加载")
                    return {**cached.result, "cache": {"hit": True, "source_evidence_id": cached.id}}
        if kind == "explanation":
            from mingjian.explain import explain
            from mingjian.policies import review_priority

            output = explain(
                bundle, values, payload.get("mode", "standard"), payload.get("seed", 17), progress
            )
            priority = review_priority(bundle, values)
            if priority:
                output["diagnostics"]["review_policy"] = priority
                if priority["review_required"]:
                    output["diagnostics"]["reason_codes"].append("published_review_priority")
                    output["diagnostics"]["status"] = "needs_attention"
        else:
            from mingjian.counterfactual import search

            parameters = {key: value for key, value in payload.items() if key != "prediction_id"}
            variant=parameters.get("variant","legacy")
            if variant!="legacy":
                parameters.update(robust=True,support=True,method="beam",audit_n=200)
            if variant=="compare":
                parameters["variant"]="v2"
            output = search(bundle, values, progress=progress, audit_models=audit_versions, **parameters)
            if variant=="compare" and parameters.get("mode")=="historical":
                parameters["variant"]="legacy"
                output["baseline"]=search(bundle,values,progress=progress,audit_models=audit_versions,**parameters)
        return {
            **output,
            "cache": {"hit": False},
            "provenance": {
                "cache_key": signature,
                "model_checksum": model.checksum,
                "input_hash": prediction.snapshot["input_hash"],
                "policy_id": policy.id if policy else None,
            },
        }
    if kind == "experiment":
        from mingjian.experiments import run_suite

        return run_suite(progress=progress, **payload)
    if kind == "export":
        from mingjian.exports import export_case

        return export_case(payload["case_id"], actor_id)
    raise DomainError("unknown_job", "未知任务类型")


def execute_isolated(job_id: str, timeout=7200):
    """A child process is owned by exactly this job; cancellation cannot kill a neighbour."""
    log_path = settings().root / f".runtime/logs/job-{job_id}.log"
    supervisor_attempt = uid()
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    env = {
        **os.environ,
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "MINGJIAN_ROOT": str(settings().root),
    }
    with log_path.open("a", encoding="utf-8") as log_file:
        process = subprocess.Popen(
            [sys.executable, "-m", "mingjian.cli", "run-job", job_id, "--attempt-id", supervisor_attempt],
            cwd=settings().root,
            stdout=log_file,
            stderr=log_file,
            creationflags=flags,
            env=env,
        )
        started = time.monotonic()
        while process.poll() is None:
            time.sleep(0.5)
            with transaction() as session:
                job = session.get(Job, job_id)
                cancel = bool(job and job.cancel_requested)
            expired = time.monotonic() - started > timeout
            if cancel or expired:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
                with transaction() as session:
                    session.execute(
                        update(Job)
                        .where(
                            Job.id == job_id,
                            or_(
                                (Job.attempt_id == supervisor_attempt) & (Job.state == "running"),
                                (Job.attempt_id.is_(None)) & (Job.state == "queued"),
                            ),
                        )
                        .values(
                            state="cancelled" if cancel else "timeout",
                            finished_at=now(),
                            stage="已取消" if cancel else "超过任务总时限",
                        )
                    )
                break
        with transaction() as session:
            job = session.get(Job, job_id)
            if job and job.state == "running" and job.attempt_id == supervisor_attempt:
                job.state, job.stage, job.finished_at = "interrupted", "计算进程异常退出", now()
                job.error = {"code": "worker_exit", "message": f"计算进程退出，日志：{log_path.name}"}


def recover_stale():
    with transaction() as session:
        session.execute(
            update(Job)
            .where(Job.state == "running", Job.heartbeat < time.time() - settings().lease_seconds)
            .values(
                state="interrupted",
                stage="工作进程失联；可重新创建任务",
                finished_at=now(),
                error={"code": "lease_expired", "message": "计算租约过期"},
            )
        )


def worker_loop(once=False):
    while True:
        recover_stale()
        with transaction() as session:
            job = session.scalar(
                select(Job)
                .where(Job.state == "queued", Job.cancel_requested.is_(False))
                .order_by(Job.created_at)
                .limit(1)
            )
        if job:
            execute_isolated(job.id)
        elif once:
            break
        else:
            time.sleep(1)


def dispatch_outbox():
    from mingjian.queue import celery_app

    reconcile_outbox()
    with transaction() as session:
        ids = session.scalars(select(Outbox.id).where(Outbox.delivered.is_(False)).limit(50)).all()
    for item_id in ids:
        with transaction() as session:
            item = session.get(Outbox, item_id)
            job = session.get(Job, item.job_id)
            if job.state != "queued":
                item.delivered = True
                item.delivered_at = time.time()
                continue
            item.attempts += 1
            job_id, queue = job.id, "training" if job.kind == "training" else "interactive"
        # Commit intent/attempt before contacting Redis. Broker failure leaves
        # the durable intent pending; the dispatcher can retry without guessing.
        celery_app.send_task("mingjian.execute", args=[job_id], queue=queue, retry=False)
        with transaction() as session:
            item = session.get(Outbox, item_id)
            item.delivered = True
            item.delivered_at = time.time()


def reconcile_outbox(redelivery_seconds=120):
    """Repair acknowledged-but-never-claimed intents after broker message loss.

    Redelivery can duplicate messages while workers are busy. Only the atomic
    queued->running SQL claim may start computation, so evidence stays singular.
    """
    with transaction() as session:
        items = session.scalars(
            select(Outbox)
            .join(Job, Job.id == Outbox.job_id)
            .where(
                Outbox.delivered.is_(True),
                Job.state == "queued",
                Job.cancel_requested.is_(False),
                or_(Outbox.delivered_at.is_(None), Outbox.delivered_at < time.time() - redelivery_seconds),
            )
        ).all()
        for item in items:
            item.delivered = False
            item.delivered_at = None
        return len(items)
