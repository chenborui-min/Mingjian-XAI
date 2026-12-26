"""Real PostgreSQL + Redis + Celery transport/fault checks in an isolated namespace."""

import argparse
import hashlib
import json
import os
import runpy
import subprocess
import sys
import time
import uuid
from pathlib import Path

import psutil
import psycopg
from psycopg import sql


def wait_until(probe, timeout=90):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = probe()
        if result:
            return result
        time.sleep(0.1)
    raise TimeoutError("Expected integration state was not reached")


def kill_owned(process):
    if process is None or process.poll() is not None:
        return
    parent = psutil.Process(process.pid)
    descendants = parent.children(recursive=True)
    for child in reversed(descendants):
        try:
            child.terminate()
        except psutil.NoSuchProcess:
            pass
    parent.terminate()
    _, alive = psutil.wait_procs([*descendants, parent], timeout=5)
    for child in alive:
        child.kill()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--service-config", type=Path)
    parser.add_argument("--pool", choices=["solo", "prefork"], default="solo")
    parser.add_argument("--skip-broker-fault", action="store_true")
    parser.add_argument("--report", type=Path, default=Path(".runtime/verification/celery-verification.json"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.service_config:
        services = json.loads(args.service_config.read_text(encoding="utf-8"))
    else:
        secret = json.loads((root / ".runtime/services/credentials.json").read_text(encoding="utf-8"))[
            "postgres_password"
        ]
        services = {
            "postgres": {"host": "127.0.0.1", "port": 55432, "user": "mingjian", "password": secret},
            "redis": {"host": "127.0.0.1", "port": 56379},
        }
    pg, broker = services["postgres"], services["redis"]
    identity = uuid.uuid4().hex[:12]
    database = "mj_queue_" + identity
    with psycopg.connect(**pg, dbname="postgres", autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    work = root / ".runtime/integration" / database
    work.mkdir(parents=True)
    env = {
        **os.environ,
        "MINGJIAN_ROOT": str(work),
        "MINGJIAN_DATABASE_URL": f"postgresql+psycopg://{pg['user']}:{pg['password']}@{pg['host']}:{pg['port']}/{database}",
        "MINGJIAN_EXECUTOR": "celery",
        "MINGJIAN_BROKER_URL": f"redis://{broker['host']}:{broker['port']}/13",
        "MINGJIAN_BROKER_KEY_PREFIX": "test:" + identity + ":",
        "MINGJIAN_TRAINING_DEVICE": "cpu",
        "PYTHONIOENCODING": "utf-8",
    }
    os.environ.update(env)
    from fastapi.testclient import TestClient
    from mingjian.api import create_app
    from mingjian.auth import bootstrap_users
    from mingjian.common import atomic_json, now
    from mingjian.data import register_frame
    from mingjian.db import Evidence, Job, Outbox, init_db, transaction
    from mingjian.jobs import cancel_job, dispatch_outbox, reconcile_outbox, recover_stale
    from mingjian.models import train_family
    from mingjian.queue import celery_app
    from redis import Redis
    from sqlalchemy import func, select

    init_db()
    bootstrap_users()
    fixture = runpy.run_path(str(root / "backend/tests/conftest.py"))["synthetic_credit"]
    data = register_frame(
        fixture(1000), "credit", {"source": "isolated integration fixture", "synthetic": True}
    )
    model = train_family(data.id, "logistic")
    sample = fixture(1000).iloc[0].drop("target").to_dict()
    from mingjian.common import plain

    sample = plain(sample)
    credentials = json.loads((work / ".runtime/credentials.json").read_text(encoding="utf-8"))
    worker = None
    worker_logs = []
    report = {
        "at": now(),
        "database": database,
        "transport": "real PostgreSQL17/Redis7/Celery",
        "pool": args.pool,
        "platform": sys.platform,
        "compute_isolation": "owned subprocesses",
        "broker_fault_skipped": args.skip_broker_fault,
        "source_files": {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted((root / "backend/src/mingjian").glob("*.py"))
        },
        "checks": [],
    }
    report_path = root / args.report

    def record(name, **details):
        report["checks"].append({"name": name, "passed": True, **details})
        atomic_json(report_path, report)
        print(name, "PASS", flush=True)

    def start_worker():
        log_path = work / f"celery-worker-{len(worker_logs)}.log"
        handle = log_path.open("w", encoding="utf-8")
        worker_logs.append(handle)
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "celery",
                "-A",
                "mingjian.queue:celery_app",
                "worker",
                "--pool=" + args.pool,
                "--concurrency=" + ("2" if args.pool == "prefork" else "1"),
                "-Q",
                "interactive,training",
                "--loglevel=INFO",
                "--without-gossip",
                "--without-mingle",
                "--without-heartbeat",
            ],
            cwd=root,
            env=env,
            stdout=handle,
            stderr=subprocess.STDOUT,
            creationflags=flags,
        )
        wait_until(
            lambda: (
                process.poll() is None and "ready." in log_path.read_text(encoding="utf-8", errors="replace")
            ),
            90,
        )
        return process

    def state(job_id):
        with transaction() as session:
            return session.get(Job, job_id).state

    try:
        with TestClient(create_app()) as client:
            response = client.post(
                "/api/v1/auth/login", json={"username": "admin", "password": credentials["admin"]["password"]}
            )
            assert response.status_code == 200
            client.headers["x-csrf-token"] = response.json()["csrf_token"]
            case = client.post(
                "/api/v1/cases",
                json={"dataset_id": data.id, "title": "Real transport test fixture", "values": sample},
            ).json()
            prediction = client.post(
                "/api/v1/predictions", json={"case_id": case["id"], "model_id": model.id}
            ).json()
            worker = start_worker()
            job = client.post("/api/v1/explanations", json={"prediction_id": prediction["id"]}).json()
            dispatch_outbox()
            celery_app.send_task("mingjian.execute", args=[job["id"]], queue="interactive", retry=False)
            celery_app.send_task("mingjian.execute", args=[job["id"]], queue="interactive", retry=False)
            wait_until(lambda: state(job["id"]) == "succeeded")
            time.sleep(2)
            with transaction() as session:
                count = session.scalar(
                    select(func.count()).select_from(Evidence).where(Evidence.job_id == job["id"])
                )
            assert count == 1
            record("duplicate_messages_single_evidence", job_id=job["id"], evidence_count=count)

            training = client.post(
                "/api/v1/training",
                json={"dataset_id": data.id, "families": ["ft_transformer"], "profile": "research"},
            ).json()
            dispatch_outbox()
            wait_until(lambda: state(training["id"]) == "running")
            cancel_job(training["id"])
            wait_until(lambda: state(training["id"]) == "cancelled", 30)
            record("running_task_cancelled", job_id=training["id"])

            redis = Redis(**broker, db=13, socket_timeout=3)
            if not args.skip_broker_fault:
                if args.service_config:
                    raise RuntimeError(
                        "External services need host-controlled outage recovery; use --skip-broker-fault"
                    )
                redis.shutdown(nosave=True)
                pending = client.post(
                    "/api/v1/counterfactuals", json={"prediction_id": prediction["id"], "mode": "action"}
                ).json()
                started = time.monotonic()
                failed = False
                try:
                    dispatch_outbox()
                except Exception:
                    failed = True
                assert failed and state(pending["id"]) == "queued"
                with transaction() as session:
                    intent = session.scalar(select(Outbox).where(Outbox.job_id == pending["id"]))
                    assert not intent.delivered and intent.attempts >= 1
                record(
                    "broker_outage_preserves_durable_intent",
                    dispatch_failure_seconds=time.monotonic() - started,
                    job_id=pending["id"],
                )
                service_env = {**os.environ}
                service_env.pop("MINGJIAN_ROOT", None)
                service_env.pop("MINGJIAN_DATABASE_URL", None)
                subprocess.run(
                    [sys.executable, "scripts/service_environment.py", "start"],
                    cwd=root,
                    env=service_env,
                    check=True,
                    stdout=subprocess.DEVNULL,
                    timeout=180,
                )
                dispatch_outbox()
                wait_until(lambda: state(pending["id"]) == "succeeded", 120)
                record("broker_restart_recovers_pending_job", job_id=pending["id"])

            # Kill only this verification's worker and its owned compute child.
            lost = client.post(
                "/api/v1/training",
                json={"dataset_id": data.id, "families": ["ft_transformer"], "profile": "research"},
            ).json()
            dispatch_outbox()
            wait_until(lambda: state(lost["id"]) == "running")
            kill_owned(worker)
            worker = None
            with transaction() as session:
                session.get(Job, lost["id"]).heartbeat = 0  # Inject elapsed lease instead of waiting 900s.
            recover_stale()
            assert state(lost["id"]) == "interrupted"
            record("worker_loss_is_interrupted_not_succeeded", job_id=lost["id"], lease_clock_injected=True)

            # Lose one already-published, unclaimed broker message deliberately.
            replay = client.post("/api/v1/exports", json={"case_id": case["id"]}).json()
            dispatch_outbox()
            redis.delete(env["MINGJIAN_BROKER_KEY_PREFIX"] + "interactive")
            with transaction() as session:
                intent = session.scalar(select(Outbox).where(Outbox.job_id == replay["id"]))
                intent.delivered_at = 0
            assert reconcile_outbox() >= 1
            worker = start_worker()
            dispatch_outbox()
            wait_until(lambda: state(replay["id"]) == "succeeded")
            record("lost_unclaimed_message_reconciled", job_id=replay["id"])
            report["passed"] = True
            atomic_json(report_path, report)
    except BaseException as error:
        report["failure"] = {"type": type(error).__name__, "message": str(error)}
        atomic_json(report_path, report)
        raise
    finally:
        kill_owned(worker)
        for handle in worker_logs:
            handle.close()


if __name__ == "__main__":
    main()
