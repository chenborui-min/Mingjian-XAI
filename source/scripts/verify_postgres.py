"""Migrate and test a fresh real PostgreSQL database, without touching demo state."""

import argparse
import json
import os
import subprocess
import sys
import time
import uuid

import psycopg
from mingjian.common import atomic_json, file_hash, now
from mingjian.config import settings
from mingjian.experiments import source_fingerprint


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--service-config")
    parser.add_argument("--report", default=".runtime/verification/postgres-verification.json")
    parser.add_argument("--junit", default=".runtime/verification/postgres-junit.xml")
    args = parser.parse_args()
    root = settings().root
    if args.service_config:
        connect = json.loads((root / args.service_config).read_text(encoding="utf-8"))["postgres"]
    else:
        secret = json.loads((root / ".runtime/services/credentials.json").read_text(encoding="utf-8"))[
            "postgres_password"
        ]
        connect = dict(host="127.0.0.1", port=55432, user="mingjian", password=secret)
    database = "mj_test_" + uuid.uuid4().hex[:12]
    with psycopg.connect(dbname="postgres", autocommit=True, connect_timeout=10, **connect) as connection:
        version = connection.execute("SELECT version()").fetchone()[0]
        from psycopg import sql

        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))
    run_root = root / ".runtime/integration" / database
    run_root.mkdir(parents=True)
    url = f"postgresql+psycopg://{connect['user']}:{connect['password']}@{connect['host']}:{connect['port']}/{database}"
    env = {
        **os.environ,
        "MINGJIAN_DATABASE_URL": url,
        "MINGJIAN_TEST_DATABASE_URL": url,
        "MINGJIAN_ROOT": str(run_root),
        "PYTHONIOENCODING": "utf-8",
        "MINGJIAN_TRAINING_DEVICE": "cpu",
    }
    report = {
        "at": now(),
        "database": database,
        "server": version,
        "steps": [],
        "source_hash": source_fingerprint(),
    }
    for name, arguments in [
        ("migration", ["-m", "alembic", "upgrade", "head"]),
        ("migration_idempotence", ["-m", "alembic", "upgrade", "head"]),
        ("schema_drift", ["-m", "alembic", "check"]),
        (
            "backend_postgres",
            [
                "-m",
                "pytest",
                "-q",
                "--basetemp",
                str(run_root / "pytest"),
                "--junitxml",
                str(root / args.junit),
            ],
        ),
    ]:
        started = time.monotonic()
        log = root / ".runtime/logs" / ("postgres-" + name + ".log")
        with log.open("w", encoding="utf-8") as output:
            result = subprocess.run(
                [sys.executable, *arguments],
                cwd=root,
                env=env,
                stdout=output,
                stderr=subprocess.STDOUT,
                timeout=600,
            )
        report["steps"].append(
            {
                "name": name,
                "exit_code": result.returncode,
                "seconds": time.monotonic() - started,
                "log": str(log.relative_to(root)),
                "log_sha256": file_hash(log),
            }
        )
        atomic_json(root / args.report, report)
        print(name, "PASS" if result.returncode == 0 else "FAIL", flush=True)
        if result.returncode:
            raise SystemExit(result.returncode)
    report["passed"] = True
    report["junit_sha256"] = file_hash(root / args.junit)
    if source_fingerprint() != report["source_hash"]:
        raise RuntimeError("Backend source changed during PostgreSQL verification")
    atomic_json(root / args.report, report)


if __name__ == "__main__":
    main()
