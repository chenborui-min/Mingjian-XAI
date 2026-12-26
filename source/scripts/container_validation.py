"""Reproducible, isolated Linux deployment checks using the project daemon."""

import argparse
import json
import os
import re
import secrets
import shlex
import subprocess
import sys
import time
from pathlib import Path

import httpx
from mingjian.common import atomic_json, file_hash, now
from mingjian.experiments import source_fingerprint

ROOT = Path(__file__).resolve().parents[1]
LINUX = "/mnt/" + ROOT.drive[0].lower() + ROOT.as_posix()[2:] if os.name == "nt" else ROOT.as_posix()
TARGET = LINUX + "/.runtime/c/verify"
ENV = ROOT / ".runtime/compose-verification.env"
PREFIX = [
    "compose",
    "--env-file",
    ".runtime/compose-verification.env",
    "-p",
    "mingjian-verification",
    "-f",
    "compose.yaml",
]
if os.name == "nt":
    PREFIX += ["-f", "compose.validation-host.yaml"]


def docker(*args, timeout=900):
    command = (
        [sys.executable, "scripts/container_runtime.py", "--timeout", str(timeout), "--", *args]
        if os.name == "nt"
        else ["docker", *args]
    )
    result = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout + 30,
    )
    if result.returncode:
        # Configuration and account contents are deliberately never echoed.
        (ROOT / ".runtime/logs/container-validation-error.log").write_text(
            result.stdout + "\n" + result.stderr, encoding="utf-8"
        )
        raise RuntimeError(
            "Docker operation failed (exit " + str(result.returncode) + "): " + " ".join(args[:2])
        )
    return result.stdout.strip()


def compose(*args, timeout=900):
    return docker(*PREFIX, *args, timeout=timeout)


def run_code(code, timeout=180):
    return compose("exec", "-T", "api", "python", "-c", code, timeout=timeout)


def wsl(script):
    result = subprocess.run(
        ["wsl.exe", "-d", "Ubuntu-20.04", "-u", "root", "--exec", "/bin/bash", "-s"]
        if os.name == "nt"
        else ["/bin/bash", "-s"],
        input=("set -eu\n" + script).encode(),
        capture_output=True,
        timeout=900,
    )
    if result.returncode:
        raise RuntimeError(
            "Workspace-contained Linux setup failed: " + result.stdout.decode("utf-8", "replace")[-1000:]
        )


def save_container_json(relative, target):
    value = json.loads(run_code(f"from pathlib import Path; print(Path({relative!r}).read_text())"))
    atomic_json(ROOT / target, value)
    return value


def prepare():
    if not ENV.exists():
        values = {
            "POSTGRES_PASSWORD": secrets.token_urlsafe(32),
            "MINGJIAN_IMAGE": "mingjian-xai:verified",
            "MINGJIAN_PUBLISHED_PORT": "8183",
            "MINGJIAN_ALLOWED_ORIGINS": '["http://127.0.0.1:8183","http://localhost:8183"]',
            **{
                "MINGJIAN_" + key + "_DIR": TARGET + "/" + directory
                for key, directory in {
                    "STATE": "state",
                    "CACHE": "cache",
                    "DATA": "data",
                    "ARTIFACTS": "artifacts",
                    "POSTGRES": "postgres",
                    "REDIS": "redis",
                }.items()
            },
        }
        ENV.write_text("\n".join(f"{k}='{v}'" for k, v in values.items()) + "\n", encoding="utf-8")
    else:
        text = ENV.read_text(encoding="utf-8")
        ENV.write_text(
            re.sub(r"(?m)^MINGJIAN_IMAGE=.*$", "MINGJIAN_IMAGE='mingjian-xai:verified'", text),
            encoding="utf-8",
        )
    wsl(
        "mkdir -p "
        + " ".join(
            shlex.quote(TARGET + "/" + n)
            for n in ("state", "cache", "data", "artifacts", "postgres", "redis")
        )
        + "\nchown -R 10001:10001 "
        + " ".join(shlex.quote(TARGET + "/" + n) for n in ("state", "cache", "data", "artifacts"))
        + "\n"
    )
    compose("config", "--quiet")
    print("Prepared isolated verification volumes; no source accounts transferred", flush=True)


def start():
    prepare()
    compose("up", "-d", "--no-build", timeout=1200)
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        try:
            response = httpx.get("http://localhost:8183/api/v1/health", timeout=3)
            if response.status_code == 200:
                print("Linux deployment healthy: http://localhost:8183", flush=True)
                return
        except httpx.HTTPError:
            pass
        time.sleep(2)
    raise RuntimeError("Linux API did not become healthy")


def registry():
    envelope_path = ROOT / ".runtime/verification/registry-export.json"
    subprocess.run(
        [sys.executable, "scripts/registry_transfer.py", "export", str(envelope_path)], cwd=ROOT, check=True
    )
    envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
    commands = []
    for name in envelope["files"]:
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts or relative.parts[0] not in {"data", "artifacts"}:
            raise RuntimeError("Unexpected exported artifact path")
        destination = TARGET + "/" + name
        commands.append("mkdir -p " + shlex.quote(str(Path(destination).parent).replace("\\", "/")))
        commands.append("cp -- " + shlex.quote(LINUX + "/" + name) + " " + shlex.quote(destination))
    for source, target in (
        (envelope_path, "registry-export.json"),
        (ROOT / ".runtime/verification/portability-reference.json", "portability-reference.json"),
    ):
        if not source.exists():
            raise RuntimeError("Generate the portability reference before transfer")
        commands.append(
            "cp -- "
            + shlex.quote(LINUX + "/" + source.relative_to(ROOT).as_posix())
            + " "
            + shlex.quote(TARGET + "/data/" + target)
        )
    commands.append(
        "chown -R 10001:10001 " + shlex.quote(TARGET + "/data") + " " + shlex.quote(TARGET + "/artifacts")
    )
    wsl("\n".join(commands) + "\n")
    for name in ("registry_transfer.py", "verify_portability.py", "verify_celery.py", "verify_postgres.py"):
        compose("cp", LINUX + "/scripts/" + name, "api:/app/.runtime/" + name)
    compose(
        "exec",
        "-T",
        "api",
        "python",
        ".runtime/registry_transfer.py",
        "import",
        "data/registry-export.json",
        "--publish",
    )
    print(
        "Imported",
        len(envelope["tables"]["models"]),
        "hash-verified model packages into fresh Linux registry",
        flush=True,
    )


def seed():
    compose("exec", "-T", "api", "python", "scripts/seed_demo.py", timeout=1800)
    save_container_json(".runtime/demo-cases.json", ".runtime/verification/container-demo-cases.json")
    save_container_json(".runtime/credentials.json", ".runtime/verification/container-credentials.json")
    print("Saved real D_gate demo cases and private test credentials", flush=True)


def verify():
    record = {
        "at": now(),
        "source_hash": source_fingerprint(),
        "checks": [],
        "network_configuration": "loopback host-network validation override"
        if os.name == "nt"
        else "managed Docker compose bridge",
    }
    report_path = ROOT / ".runtime/verification/container-verification.json"

    def record_check(name, **details):
        record["checks"].append({"name": name, "passed": True, **details})
        atomic_json(report_path, record)
        print(name, "PASS", flush=True)

    compose("exec", "-T", "api", "python", "-m", "pip", "check")
    record_check("linux_dependency_consistency", lock_sha256=file_hash(ROOT / "requirements-linux-lock.txt"))
    compose("exec", "-T", "api", "python", "-m", "alembic", "upgrade", "head")
    compose("exec", "-T", "api", "python", "-m", "alembic", "check")
    record_check("linux_migration_idempotence_and_schema")
    compose(
        "exec",
        "-T",
        "api",
        "python",
        ".runtime/verify_portability.py",
        "verify",
        "data/portability-reference.json",
        timeout=600,
    )
    portable = save_container_json(
        ".runtime/verification/model-portability.json", ".runtime/verification/model-portability-linux.json"
    )
    record_check("all_model_cpu_portability", count=len(portable["models"]))
    # A separate database and Redis namespace exercise a real Linux prefork pool.
    run_code(
        "from sqlalchemy.engine import make_url; from urllib.parse import urlparse; import os,json; from pathlib import Path; u=make_url(os.environ['MINGJIAN_DATABASE_URL']); b=urlparse(os.environ['MINGJIAN_BROKER_URL']); p=Path('.runtime/services/container-integration.json'); p.parent.mkdir(parents=True,exist_ok=True); p.write_text(json.dumps({'postgres':{'host':u.host,'port':u.port or 5432,'user':u.username,'password':u.password},'redis':{'host':b.hostname,'port':b.port or 6379}}))"
    )
    compose(
        "exec",
        "-T",
        "api",
        "python",
        ".runtime/verify_postgres.py",
        "--service-config",
        ".runtime/services/container-integration.json",
        "--report",
        ".runtime/verification/postgres-linux.json",
        "--junit",
        ".runtime/verification/postgres-linux-junit.xml",
        timeout=1200,
    )
    postgres = save_container_json(
        ".runtime/verification/postgres-linux.json", ".runtime/verification/postgres-linux.json"
    )
    compose(
        "cp",
        "api:/app/.runtime/verification/postgres-linux-junit.xml",
        LINUX + "/.runtime/verification/postgres-linux-junit.xml",
    )
    record_check("linux_postgres_full_backend_regression", source_hash=postgres["source_hash"])
    compose(
        "exec",
        "-T",
        "api",
        "python",
        ".runtime/verify_celery.py",
        "--service-config",
        ".runtime/services/container-integration.json",
        "--pool",
        "prefork",
        "--skip-broker-fault",
        "--report",
        ".runtime/verification/celery-linux.json",
        timeout=1200,
    )
    celery = save_container_json(
        ".runtime/verification/celery-linux.json", ".runtime/verification/celery-linux.json"
    )
    record_check("linux_prefork_faults", checks=[c["name"] for c in celery["checks"]], pool=celery["pool"])
    record["passed"] = True
    atomic_json(report_path, record)


def broker_fault():
    accounts = json.loads(
        (ROOT / ".runtime/verification/container-credentials.json").read_text(encoding="utf-8")
    )
    demo = json.loads((ROOT / ".runtime/verification/container-demo-cases.json").read_text(encoding="utf-8"))
    client = httpx.Client(base_url="http://localhost:8183/api/v1", timeout=30)
    login = client.post("/auth/login", json={"username": "admin", "password": accounts["admin"]["password"]})
    login.raise_for_status()
    client.headers["x-csrf-token"] = login.json()["csrf_token"]
    compose("stop", "redis")
    try:
        result = client.post("/exports", json={"case_id": demo[0]["case_id"]})
        result.raise_for_status()
        job_id = result.json()["id"]
        time.sleep(10)
        job = client.get("/jobs/" + job_id).json()
        assert job["state"] == "queued"
        intent = json.loads(
            run_code(
                "import json; from sqlalchemy import select; from mingjian.db import Outbox,transaction; "
                + f"\nwith transaction() as s:\n o=s.scalar(select(Outbox).where(Outbox.job_id=={job_id!r})); print(json.dumps({{'delivered':o.delivered,'attempts':o.attempts}}))"
            )
        )
        assert not intent["delivered"] and intent["attempts"] >= 1
    finally:
        compose("start", "redis")
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        job = client.get("/jobs/" + job_id).json()
        if job["state"] == "succeeded":
            atomic_json(
                ROOT / ".runtime/verification/container-broker-fault.json",
                {
                    "at": now(),
                    "source_hash": source_fingerprint(),
                    "job_id": job_id,
                    "actual_redis_container_stopped": True,
                    "durable_outbox": intent,
                    "recovered_state": job["state"],
                    "passed": True,
                },
            )
            print("Linux Redis service outage and durable recovery PASS", flush=True)
            return
        if job["state"] in {"failed", "cancelled", "interrupted", "timeout"}:
            raise RuntimeError("Recovered broker job did not succeed")
        time.sleep(2)
    raise RuntimeError("Queued intent did not recover after broker restart")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["prepare", "start", "registry", "seed", "verify", "broker-fault"])
    args = parser.parse_args()
    {
        "prepare": prepare,
        "start": start,
        "registry": registry,
        "seed": seed,
        "verify": verify,
        "broker-fault": broker_fault,
    }[args.stage]()


if __name__ == "__main__":
    main()
