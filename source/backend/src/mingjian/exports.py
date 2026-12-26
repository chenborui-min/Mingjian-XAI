import hashlib
import html
import io
import zipfile

from sqlalchemy import select

from mingjian.common import DomainError, atomic_bytes, canonical, digest, file_hash, now
from mingjian.config import settings
from mingjian.db import AuditEvent, Case, Evidence, Prediction, Review, transaction, uid


def export_case(case_id, actor_id):
    with transaction() as session:
        case = session.get(Case, case_id)
        if not case:
            raise DomainError("case_not_found", "案例不存在", 404)
        predictions = session.scalars(select(Prediction).where(Prediction.case_id == case_id)).all()
        evidence = session.scalars(
            select(Evidence).where(Evidence.prediction_id.in_([p.id for p in predictions]))
        ).all()
        reviews = session.scalars(select(Review).where(Review.case_id == case_id)).all()
        events = session.scalars(
            select(AuditEvent).where(AuditEvent.case_id == case_id).order_by(AuditEvent.created_at)
        ).all()
        snapshot = {
            "schema_version": 2,
            "exported_at": now(),
            "case": {
                "id": case.id,
                "title": case.title,
                "input": case.input,
                "input_hash": case.input_hash,
                "dataset_id": case.dataset_id,
                "state": case.state,
            },
            "predictions": [
                {"id": p.id, "snapshot": p.snapshot, "sha256": p.snapshot_hash} for p in predictions
            ],
            "evidence": [
                {
                    "id": e.id,
                    "prediction_id": e.prediction_id,
                    "kind": e.kind,
                    "result": e.result,
                    "sha256": e.checksum,
                }
                for e in evidence
            ],
            "reviews": [
                {
                    "id": r.id,
                    "prediction_id": r.prediction_id,
                    "decision": r.decision,
                    "comment": r.comment,
                    "created_at": r.created_at,
                }
                for r in reviews
            ],
            "events": [{"kind": e.kind, "data": e.data, "created_at": e.created_at} for e in events],
        }
    escaped = html.escape(canonical(snapshot))
    report = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
    <title>明鉴 · {html.escape(case.title)}</title><style>body{{font:15px/1.7 system-ui;max-width:1060px;margin:48px auto;padding:0 24px;color:#172b3a}}
    h1{{color:#17625f}}pre{{white-space:pre-wrap;overflow-wrap:anywhere;background:#f3f6f8;padding:24px;border-radius:12px}}
    small{{color:#63758a}}</style><h1>明鉴 XAI · 案例证据快照</h1><p>{html.escape(case.title)}</p>
    <small>包含冻结预测、解释、条件对照和人工复核记录。历史条件对照不表示真实行动效果。</small><pre>{escaped}</pre></html>"""
    contents = {
        "case_snapshot.json": canonical(snapshot).encode("utf-8"),
        "case_evidence.html": report.encode("utf-8"),
    }
    manifest = {
        "format": 2,
        "exported_at": now(),
        "case_id": case.id,
        "files": {
            name: {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
            for name, data in contents.items()
        },
    }
    contents["manifest.json"] = canonical(manifest).encode("utf-8")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in contents.items():
            archive.writestr(name, data)
    path = settings().root / f"artifacts/exports/{uid()}.zip"
    atomic_bytes(path, output.getvalue())
    with transaction() as session:
        session.add(
            AuditEvent(
                case_id=case.id,
                actor_id=actor_id,
                kind="case.exported",
                data={"artifact_hash": file_hash(path), "snapshot_hash": digest(snapshot)},
            )
        )
    return {
        "path": path.relative_to(settings().root).as_posix(),
        "sha256": file_hash(path),
        "files": list(contents),
    }
