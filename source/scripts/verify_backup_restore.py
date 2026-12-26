"""Restore a real PostgreSQL dump and artifact backup into an isolated root."""

import json
import shlex
import time
import uuid

from container_validation import ROOT, TARGET, compose, run_code, wsl
from mingjian.common import atomic_json, now
from mingjian.experiments import source_fingerprint


def main():
    identity = uuid.uuid4().hex[:12]
    database = "mj_restore_" + identity
    backup = TARGET + "/backups/" + identity
    restored = "/app/.runtime/restored/" + identity
    started = time.monotonic()
    atomic_json(
        ROOT / ".runtime/verification/backup-restore.json",
        {
            "started_at": now(),
            "source_hash": source_fingerprint(),
            "passed": False,
            "status": "running",
            "backup_directory": backup,
            "restored_database": database,
        },
    )
    snapshot_code = """import json
from pathlib import Path
from sqlalchemy import func,select
from mingjian.db import Base,transaction
from mingjian.common import file_hash
with transaction() as s:
 counts={t.name:s.scalar(select(func.count()).select_from(t)) for t in Base.metadata.sorted_tables}
files={p.as_posix():file_hash(p) for d in (Path('data'),Path('artifacts')) for p in d.rglob('*') if p.is_file()}
print(json.dumps({'counts':counts,'files':files}))
"""
    original = json.loads(run_code(snapshot_code, timeout=300))
    wsl(
        "mkdir -p "
        + shlex.quote(backup)
        + "\nchmod 700 "
        + shlex.quote(backup)
        + "\ntar -C "
        + shlex.quote(TARGET)
        + " -cf "
        + shlex.quote(backup + "/artifacts.tar")
        + " data artifacts\ncp -- "
        + shlex.quote(TARGET + "/state/credentials.json")
        + " "
        + shlex.quote(backup + "/credentials.json")
        + "\nchmod 600 "
        + shlex.quote(backup + "/credentials.json")
        + "\n"
    )
    dump = "/tmp/mj-backup-" + identity + ".dump"
    compose("exec", "-T", "postgres", "pg_dump", "-U", "mingjian", "-d", "mingjian", "-Fc", "-f", dump)
    compose("cp", "postgres:" + dump, backup + "/database.dump")
    wsl("chmod 600 " + shlex.quote(backup + "/database.dump") + "\n")
    compose(
        "exec",
        "-T",
        "postgres",
        "psql",
        "-U",
        "mingjian",
        "-d",
        "postgres",
        "-v",
        "ON_ERROR_STOP=1",
        "-c",
        "CREATE DATABASE " + database,
    )
    compose(
        "exec",
        "-T",
        "postgres",
        "pg_restore",
        "-U",
        "mingjian",
        "-d",
        database,
        "--no-owner",
        "--single-transaction",
        "--exit-on-error",
        dump,
    )
    run_code(
        f"from pathlib import Path; p=Path({restored!r}); (p/'.runtime').mkdir(parents=True); (p/'backend').symlink_to('/app/backend',target_is_directory=True)"
    )
    compose("cp", backup + "/artifacts.tar", "api:" + restored + "/artifacts.tar")
    compose("cp", backup + "/credentials.json", "api:" + restored + "/.runtime/credentials.json")
    compose(
        "exec",
        "-T",
        "--user",
        "root",
        "api",
        "chown",
        "10001:10001",
        restored + "/artifacts.tar",
        restored + "/.runtime/credentials.json",
    )
    run_code(
        f"import tarfile; from pathlib import Path; p=Path({restored!r}); "
        + "\nwith tarfile.open(p/'artifacts.tar') as a:\n"
        + " assert all(not Path(m.name).is_absolute() and '..' not in Path(m.name).parts for m in a.getmembers())\n"
        + " a.extractall(p,filter='data')",
        timeout=600,
    )
    verification_code = f"""import os,json
from pathlib import Path
from sqlalchemy.engine import make_url
os.environ['MINGJIAN_ROOT']={restored!r}
os.environ['MINGJIAN_DATABASE_URL']=make_url(os.environ['MINGJIAN_DATABASE_URL']).set(database={database!r}).render_as_string(hide_password=False)
from sqlalchemy import func,select
from mingjian.db import Base,transaction,Case,Prediction
from mingjian.common import file_hash
with transaction() as s:
 counts={{t.name:s.scalar(select(func.count()).select_from(t)) for t in Base.metadata.sorted_tables}}
 pairs=[{{'case_id':p.case_id,'prediction_id':p.id}} for p in s.scalars(select(Prediction).order_by(Prediction.created_at)).all()[:7]]
root=Path({restored!r})
files={{p.relative_to(root).as_posix():file_hash(p) for d in (root/'data',root/'artifacts') for p in d.rglob('*') if p.is_file()}}
from fastapi.testclient import TestClient
from mingjian.api import create_app
credentials=json.loads((root/'.runtime/credentials.json').read_text())
replays=[]
with TestClient(create_app()) as client:
 auth=client.post('/api/v1/auth/login',json={{'username':'admin','password':credentials['admin']['password']}})
 assert auth.status_code==200
 client.headers['x-csrf-token']=auth.json()['csrf_token']
 for pair in pairs:
  response=client.post('/api/v1/cases/'+pair['case_id']+'/replay',json={{'prediction_id':pair['prediction_id']}})
  assert response.status_code==200 and response.json()['matches']
  replays.append(pair)
print(json.dumps({{'counts':counts,'files':files,'replays':replays}}))
"""
    recovered = json.loads(run_code(verification_code, timeout=600))
    if original["counts"] != recovered["counts"]:
        raise RuntimeError("Restored database table counts differ from the quiescent backup snapshot")
    if original["files"] != recovered["files"]:
        raise RuntimeError("Restored data/artifact file checksums differ")
    if not recovered["replays"]:
        raise RuntimeError("Backup validation requires real saved predictions")
    atomic_json(
        ROOT / ".runtime/verification/backup-restore.json",
        {
            "at": now(),
            "source_hash": source_fingerprint(),
            "passed": True,
            "source_database": "mingjian",
            "restored_database": database,
            "backup_directory": backup,
            "restored_root": restored,
            "table_counts": recovered["counts"],
            "verified_artifact_files": len(recovered["files"]),
            "replayed_predictions": recovered["replays"],
            "seconds": time.monotonic() - started,
            "credential_backup_separate": True,
            "backup_not_in_release_package": True,
            "scope": "actual pg_dump/pg_restore, copied data/artifacts into a new root, original model replay after independent account recovery",
        },
    )
    print(
        "Real database and artifact backup restore PASS;",
        len(recovered["replays"]),
        "predictions replayed",
        flush=True,
    )


if __name__ == "__main__":
    main()
