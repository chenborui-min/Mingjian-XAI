import hashlib
import logging
import secrets
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import Depends, FastAPI, File, Header, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from mingjian import __version__
from mingjian.auth import (
    bootstrap_users,
    current_user,
    require_admin,
    require_write,
    token_hash,
    verify_password,
)
from mingjian.common import DomainError, digest, now, plain
from mingjian.config import settings
from mingjian.data import get_dataset, import_csv, load_frame, public_profile, validate_input
from mingjian.db import (
    ActivePolicy,
    ActiveRelease,
    AuditEvent,
    Case,
    Dataset,
    Evidence,
    Experiment,
    Job,
    LoginSession,
    Model,
    Policy,
    Prediction,
    Release,
    Review,
    User,
    init_db,
    transaction,
)
from mingjian.jobs import cancel_job, enqueue
from mingjian.schemas import (
    CaseRequest,
    CounterfactualRequest,
    ExperimentRequest,
    ExplainRequest,
    LoginRequest,
    PredictRequest,
    ReviewRequest,
    TrainingRequest,
)

log = logging.getLogger(__name__)
login_attempts = defaultdict(deque)
login_lock = threading.Lock()


def row_dict(row):
    return {column.name: plain(getattr(row, column.name)) for column in row.__table__.columns}


def get_case(case_id, user):
    with transaction() as session:
        case = session.get(Case, case_id)
        if not case:
            raise DomainError("case_not_found", "案例不存在", 404)
        if user.role == "analyst" and case.owner_id != user.id:
            raise DomainError("forbidden", "无权查看该案例", 403)
        return case


def get_prediction(prediction_id, user):
    with transaction() as session:
        prediction = session.get(Prediction, prediction_id)
        if not prediction:
            raise DomainError("prediction_not_found", "预测快照不存在", 404)
    get_case(prediction.case_id, user)
    return prediction


def new_job(kind, user, key, payload):
    require_write(user)
    with transaction() as session:
        if key and session.scalar(
            select(Job).where(Job.actor_id == user.id, Job.kind == kind, Job.idempotency_key == key)
        ):
            return row_dict(enqueue(kind, user.id, key, payload))
        active = session.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.actor_id == user.id, Job.state.in_(["queued", "running"]))
        )
        if active >= 12:
            raise DomainError("queue_limit", "待处理任务较多，请等待当前任务完成", 429)
    return row_dict(enqueue(kind, user.id, key or str(uuid4()), payload))


@asynccontextmanager
async def lifespan(app):
    init_db()
    bootstrap_users()
    yield


def create_app():
    app = FastAPI(
        title="明鉴 XAI · 决策证据 API",
        version=__version__,
        lifespan=lifespan,
        description="Immutable prediction snapshots, model-bound explanations and auditable review",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings().allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST"],
        allow_headers=["content-type", "x-csrf-token", "idempotency-key"],
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        request_id = str(uuid4())
        request.state.request_id = request_id
        started = time.perf_counter()
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api/") else "no-cache"
        log.info(
            "%s %s %s %.3fs request=%s",
            request.method,
            request.url.path,
            response.status_code,
            time.perf_counter() - started,
            request_id,
        )
        return response

    @app.exception_handler(DomainError)
    async def domain_error(request, error):
        return JSONResponse(
            status_code=error.status,
            content={
                "error": {"code": error.code, "message": error.message, "details": plain(error.details)},
                "request_id": request.state.request_id,
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, error):
        details = [
            {"field": ".".join(str(v) for v in item["loc"]), "reason": item["msg"]} for item in error.errors()
        ]
        return JSONResponse(
            status_code=422,
            content={
                "error": {"code": "invalid_request", "message": "请求参数不合法", "details": details},
                "request_id": request.state.request_id,
            },
        )

    @app.exception_handler(Exception)
    async def unexpected_error(request, error):
        log.exception("Request failed request=%s", getattr(request.state, "request_id", "unknown"))
        return JSONResponse(
            status_code=500,
            content={
                "error": {"code": "internal_error", "message": "服务处理失败，请携带请求编号查看运行日志"},
                "request_id": getattr(request.state, "request_id", "unknown"),
            },
        )

    @app.get("/api/v1/health")
    def health():
        with transaction() as session:
            session.scalar(select(1))
        return {
            "status": "ok",
            "version": __version__,
            "executor": settings().executor,
            "database": "postgresql"
            if settings().resolved_database_url.startswith("postgres")
            else "sqlite_local",
            "time": now(),
        }

    @app.post("/api/v1/auth/login")
    def login(body: LoginRequest, request: Request, response: Response):
        origin = request.headers.get("origin")
        if origin and origin not in settings().allowed_origins:
            raise DomainError("origin_rejected", "请求来源未获允许", 403)
        identifier = hashlib.sha256(f"{request.client.host}:{body.username}".encode()).hexdigest()
        with login_lock:
            attempts = login_attempts[identifier]
            while attempts and attempts[0] < time.time() - 300:
                attempts.popleft()
            if len(attempts) >= 8:
                raise DomainError("login_rate_limit", "尝试次数过多，请5分钟后重试", 429)
            attempts.append(time.time())
        with transaction() as session:
            user = session.scalar(select(User).where(User.username == body.username))
            if not user or not verify_password(body.password, user.password_hash):
                raise DomainError("invalid_credentials", "账号或密码不正确", 401)
            with login_lock:
                login_attempts[identifier].clear()
            token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            session.add(
                LoginSession(
                    token_hash=token_hash(token),
                    user_id=user.id,
                    csrf_hash=token_hash(csrf),
                    expires_at=time.time() + settings().session_hours * 3600,
                )
            )
            response.set_cookie(
                "mingjian_v2_session",
                token,
                httponly=True,
                secure=settings().cookie_secure,
                samesite="lax",
                max_age=settings().session_hours * 3600,
            )
            # A non-HttpOnly double-submit token lets a refreshed same-origin app
            # reconstruct its request header; its hash is also bound to this session.
            response.set_cookie(
                "mingjian_v2_csrf",
                csrf,
                httponly=False,
                secure=settings().cookie_secure,
                samesite="strict",
                max_age=settings().session_hours * 3600,
            )
            return {"id": user.id, "username": user.username, "role": user.role, "csrf_token": csrf}

    @app.get("/api/v1/auth/session")
    def session_info(user=Depends(current_user)):
        return {"id": user.id, "username": user.username, "role": user.role}

    @app.post("/api/v1/auth/logout")
    def logout(request: Request, response: Response, user=Depends(current_user)):
        with transaction() as session:
            token = token_hash(request.cookies.get("mingjian_v2_session", ""))
            login = session.scalar(select(LoginSession).where(LoginSession.token_hash == token))
            if login:
                session.delete(login)
        response.delete_cookie("mingjian_v2_session")
        response.delete_cookie("mingjian_v2_csrf")
        return {"status": "logged_out"}

    @app.get("/api/v1/overview")
    def overview(user=Depends(current_user)):
        with transaction() as session:
            case_filter = [Case.owner_id == user.id] if user.role == "analyst" else []
            case_count = session.scalar(select(func.count()).select_from(Case).where(*case_filter))
            review_count = session.scalar(
                select(func.count()).select_from(Case).where(*case_filter, Case.state == "review_required")
            )
            datasets = session.scalars(select(Dataset).order_by(Dataset.created_at)).all()
            jobs_query = select(Job).order_by(Job.created_at.desc()).limit(8)
            if user.role == "analyst":
                jobs_query = jobs_query.where(Job.actor_id == user.id)
            return {
                "cases": case_count,
                "pending_review": review_count,
                "models": session.scalar(select(func.count()).select_from(Model)),
                "evidence": session.scalar(select(func.count()).select_from(Evidence))
                if user.role != "analyst"
                else None,
                "datasets": [public_profile(d) for d in datasets],
                "jobs": [row_dict(j) for j in session.scalars(jobs_query)],
                "releases": [
                    row_dict(r)
                    for r in session.scalars(select(Release).order_by(Release.created_at.desc()).limit(4))
                ],
            }

    @app.get("/api/v1/datasets")
    def datasets(user=Depends(current_user)):
        with transaction() as session:
            return [public_profile(d) for d in session.scalars(select(Dataset).order_by(Dataset.created_at))]

    @app.get("/api/v1/datasets/{dataset_id}/profile")
    def dataset_profile(dataset_id: str, user=Depends(current_user)):
        return public_profile(get_dataset(dataset_id))

    @app.get("/api/v1/datasets/{dataset_id}/records")
    def records(
        dataset_id: str,
        offset: int = Query(0, ge=0),
        limit: int = Query(20, ge=1, le=100),
        split: str = "D_gate",
        user=Depends(current_user),
    ):
        dataset = get_dataset(dataset_id)
        if split == "D_test" and not dataset.profile.get("test_unsealed"):
            raise DomainError("test_sealed", "最终测试分区已封存，正式评估前不开放案例浏览", 403)
        if split not in dataset.profile["partitions"]:
            raise DomainError("unknown_split", "分区不存在", 422)
        frame = load_frame(dataset)
        selected = frame[frame.split == split]
        fields = ["row_id", *[f["key"] for f in dataset.profile["fields"]]]
        return {
            "total": len(selected),
            "split": split,
            "items": plain(selected.iloc[offset : offset + limit][fields].to_dict("records")),
        }

    @app.post("/api/v1/datasets/downloads", status_code=202)
    def download(
        body: dict, user=Depends(current_user), key: str | None = Header(None, alias="Idempotency-Key")
    ):
        require_admin(user)
        task = body.get("task")
        if task not in {"credit", "bank"}:
            raise DomainError("unknown_task", "只支持已登记的官方数据源", 422)
        return new_job("download", user, key, {"task": task})

    @app.get("/api/v1/datasets/{dataset_id}/template")
    def csv_template(dataset_id: str, user=Depends(current_user)):
        dataset = get_dataset(dataset_id)
        if dataset.task != "credit":
            raise DomainError("template_task", "当前自定义导入仅支持信用记录标准字段", 422)
        fields = [f["key"] for f in dataset.profile["fields"]]
        # Header only: a template must not expose sealed labels or invent data.
        return Response(
            content="\ufeff" + ",".join([*fields, "target"]) + "\r\n",
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="credit-schema-template.csv"'},
        )

    @app.post("/api/v1/datasets/imports", status_code=201)
    async def import_data(file: UploadFile = File(...), user=Depends(current_user)):
        require_admin(user)
        if not file.filename or not file.filename.lower().endswith(".csv"):
            raise DomainError("file_type", "请上传UTF-8编码CSV文件", 422)
        content = await file.read(settings().max_upload_bytes + 1)
        if len(content) > settings().max_upload_bytes:
            raise DomainError("file_too_large", "上传文件过大", 413)
        from starlette.concurrency import run_in_threadpool

        from mingjian.import_diagnostics import archive_csv, rejected_csv_details

        details = await run_in_threadpool(rejected_csv_details, content, None)
        if details["has_contract_violations"]:
            raise DomainError("invalid_csv", "CSV结构或数值范围不符合案例输入规则", 422, details)
        if not details["total_errors"]:
            # Byte preservation happens before registry writes; the canonical
            # dataset manifest already records this exact source SHA256.
            await run_in_threadpool(archive_csv, content)
        try:
            imported = await run_in_threadpool(import_csv, content)
        except DomainError as error:
            raise DomainError(
                error.code, error.message, error.status, {**details, "original": error.details}
            ) from error
        return public_profile(imported)

    @app.get("/api/v1/models")
    def models(user=Depends(current_user)):
        with transaction() as session:
            active = {
                r.model_id
                for r in session.scalars(
                    select(Release).join(ActiveRelease, ActiveRelease.release_id == Release.id)
                )
            }
            return [
                {**row_dict(m), "active": m.id in active}
                for m in session.scalars(select(Model).order_by(Model.created_at.desc()))
            ]

    @app.post("/api/v1/training", status_code=202)
    def training(
        body: TrainingRequest,
        user=Depends(current_user),
        key: str | None = Header(None, alias="Idempotency-Key"),
    ):
        require_admin(user)
        get_dataset(body.dataset_id)
        if any(seed < 0 or seed >= 2**31 for seed in body.seeds):
            raise DomainError("invalid_seed", "随机种子超出范围", 422)
        return new_job("training", user, key, body.model_dump())

    @app.post("/api/v1/models/{model_id}/validate")
    def model_validate(model_id: str, user=Depends(current_user)):
        require_admin(user)
        from mingjian.models import get_model, validate_model

        return validate_model(get_model(model_id))

    @app.post("/api/v1/models/{model_id}/publish")
    def publish(model_id: str, user=Depends(current_user)):
        require_admin(user)
        from mingjian.models import publish_model

        return row_dict(publish_model(model_id, user.id))

    @app.get("/api/v1/releases")
    def releases(user=Depends(current_user)):
        with transaction() as session:
            return [row_dict(r) for r in session.scalars(select(Release).order_by(Release.created_at.desc()))]

    @app.get("/api/v1/policies")
    def policies(user=Depends(current_user)):
        from mingjian.db import ActivePolicy

        with transaction() as session:
            active = set(session.scalars(select(ActivePolicy.policy_id)))
            return [
                {**row_dict(p), "active": p.id in active}
                for p in session.scalars(select(Policy).order_by(Policy.created_at.desc()))
            ]

    @app.post("/api/v1/policies/{policy_id}/publish")
    def policy_publish(policy_id: str, user=Depends(current_user)):
        require_admin(user)
        from mingjian.policies import publish_policy

        return publish_policy(policy_id, user.id)

    @app.post("/api/v1/model-releases/{release_id}/activate")
    def activate(release_id: str, user=Depends(current_user)):
        require_admin(user)
        with transaction() as session:
            release = session.get(Release, release_id)
            if not release:
                raise DomainError("release_not_found", "发布版本不存在", 404)
        from mingjian.models import publish_model

        result = publish_model(release.model_id, user.id)
        return {**row_dict(result), "restored_release_id": release_id}

    @app.get("/api/v1/cases")
    def cases(user=Depends(current_user)):
        with transaction() as session:
            query = select(Case).order_by(Case.created_at.desc())
            if user.role == "analyst":
                query = query.where(Case.owner_id == user.id)
            rows = session.scalars(query.limit(500)).all()
            ids = [c.id for c in rows]
            latest = {}
            for prediction in session.scalars(
                select(Prediction).where(Prediction.case_id.in_(ids)).order_by(Prediction.created_at.desc())
            ):
                latest.setdefault(prediction.case_id, prediction.id)
            priorities = {}
            for case_id, priority in session.execute(
                select(Prediction.case_id, Evidence.result["diagnostics"]["review_policy"])
                .join(Evidence, Evidence.prediction_id == Prediction.id)
                .join(ActivePolicy, ActivePolicy.model_id == Prediction.model_id)
                .where(
                    Prediction.id.in_(list(latest.values())),
                    Evidence.kind == "explanation",
                    Evidence.result["diagnostics"]["review_policy"]["policy_id"].as_string()
                    == ActivePolicy.policy_id,
                )
                .order_by(Evidence.created_at.desc())
            ):
                if priority:
                    priorities.setdefault(case_id, priority)
            return [{**row_dict(c), "review_priority": priorities.get(c.id)} for c in rows]

    @app.post("/api/v1/cases", status_code=201)
    def create_case(body: CaseRequest, user=Depends(current_user)):
        require_write(user)
        dataset = get_dataset(body.dataset_id)
        values = validate_input(dataset, body.values)
        if body.parent_id:
            parent = get_case(body.parent_id, user)
            if parent.dataset_id != dataset.id:
                raise DomainError("dataset_mismatch", "父案例属于不同数据版本", 409)
        if body.source_row is not None:
            frame = load_frame(dataset)
            source = frame[frame.row_id == body.source_row]
            if not len(source) or (
                source.iloc[0].split == "D_test" and not dataset.profile.get("test_unsealed")
            ):
                raise DomainError("source_unavailable", "来源记录不存在或仍处于封存分区", 403)
            source_values = validate_input(dataset, source.iloc[0][list(values)].to_dict())
            if digest(source_values) != digest(values):
                raise DomainError("source_mismatch", "输入已改变，请以手动条件对照案例保存", 409)
        with transaction() as session:
            case = Case(
                dataset_id=dataset.id,
                owner_id=user.id,
                title=body.title.strip(),
                input=values,
                input_hash=digest(values),
                source_row=body.source_row,
                parent_id=body.parent_id,
            )
            session.add(case)
            session.flush()
            session.add(
                AuditEvent(
                    case_id=case.id,
                    actor_id=user.id,
                    kind="case.created",
                    data={
                        "input_hash": case.input_hash,
                        "dataset_checksum": dataset.checksum,
                        "parent_id": body.parent_id,
                    },
                )
            )
            return row_dict(case)

    @app.get("/api/v1/cases/{case_id}")
    def case_detail(case_id: str, user=Depends(current_user)):
        case = get_case(case_id, user)
        with transaction() as session:
            predictions = session.scalars(
                select(Prediction).where(Prediction.case_id == case_id).order_by(Prediction.created_at.desc())
            ).all()
            ids = [p.id for p in predictions]
            evidence = (
                session.scalars(
                    select(Evidence)
                    .where(Evidence.prediction_id.in_(ids))
                    .order_by(Evidence.created_at.desc())
                ).all()
                if ids
                else []
            )
            return {
                **row_dict(case),
                "predictions": [row_dict(p) for p in predictions],
                "evidence": [row_dict(e) for e in evidence],
                "reviews": [
                    row_dict(r)
                    for r in session.scalars(
                        select(Review).where(Review.case_id == case_id).order_by(Review.created_at.desc())
                    )
                ],
            }

    @app.post("/api/v1/predictions")
    def predict(body: PredictRequest, user=Depends(current_user)):
        require_write(user)
        case = get_case(body.case_id, user)
        with transaction() as session:
            model_id = body.model_id
            if model_id is None:
                active = session.get(ActiveRelease, case.dataset_id)
                if not active:
                    raise DomainError(
                        "no_active_model", "该数据版本尚未发布默认模型，请先选择已训练模型", 409
                    )
                model_id = session.get(Release, active.release_id).model_id
            previous = session.scalar(
                select(Prediction).where(Prediction.case_id == case.id, Prediction.model_id == model_id)
            )
            if previous:
                return row_dict(previous)
        from mingjian.models import get_model, load_bundle

        model = get_model(model_id)
        if model.dataset_id != case.dataset_id:
            raise DomainError("dataset_mismatch", "模型与案例的数据版本不同", 409)
        started = time.perf_counter()
        bundle = load_bundle(model)
        frame = bundle.as_frame(case.input)
        encoded = bundle.encode(frame)
        base = float(bundle.base_probability(frame)[0])
        probability = float(bundle.probability(frame)[0])
        reasons = (["risk_threshold_exceeded"] if probability >= bundle.threshold else []) + (
            ["near_decision_boundary"] if abs(probability - bundle.threshold) < 0.05 else []
        )
        snapshot = plain(
            {
                "schema_version": 2,
                "dataset_id": case.dataset_id,
                "input": case.input,
                "input_hash": case.input_hash,
                "model_id": model.id,
                "model_checksum": model.checksum,
                "model_family": model.family,
                "model_name": model.name,
                "task": bundle.task,
                "base_probability": base,
                "probability": probability,
                "threshold": bundle.threshold,
                "predicted_class": int(probability >= bundle.threshold),
                "positive_label": model.manifest["positive_label"],
                "negative_label": model.manifest["negative_label"],
                "encoded_hash": digest(encoded),
                "encoded_features": encoded.shape[1],
                "review_reasons": reasons,
                "diagnostic_status": "not_computed",
                "seconds": time.perf_counter() - started,
                "pipeline": [
                    {"stage": "输入校验", "value": case.input_hash[:12]},
                    {"stage": "冻结预处理", "value": f"{encoded.shape[1]}个编码特征"},
                    {"stage": "基础模型", "value": base},
                    {"stage": "独立概率校准", "value": probability},
                    {"stage": "冻结分类阈值", "value": bundle.threshold},
                    {"stage": "复核提示", "value": reasons},
                ],
            }
        )
        try:
            with transaction() as session:
                prediction = Prediction(
                    case_id=case.id, model_id=model.id, snapshot=snapshot, snapshot_hash=digest(snapshot)
                )
                session.add(prediction)
                session.flush()
                current = session.get(Case, case.id)
                current.state, current.revision = (
                    "review_required" if reasons else "ready",
                    current.revision + 1,
                )
                session.add(
                    AuditEvent(
                        case_id=case.id,
                        actor_id=user.id,
                        kind="prediction.completed",
                        data={
                            "prediction_id": prediction.id,
                            "snapshot_hash": prediction.snapshot_hash,
                            "model_id": model.id,
                        },
                    )
                )
                return row_dict(prediction)
        except IntegrityError:
            with transaction() as session:
                previous = session.scalar(
                    select(Prediction).where(Prediction.case_id == case.id, Prediction.model_id == model_id)
                )
                if previous:
                    return row_dict(previous)
            raise

    @app.post("/api/v1/explanations", status_code=202)
    def explanation(
        body: ExplainRequest,
        user=Depends(current_user),
        key: str | None = Header(None, alias="Idempotency-Key"),
    ):
        get_prediction(body.prediction_id, user)
        return new_job("explanation", user, key, body.model_dump())

    @app.post("/api/v1/counterfactuals", status_code=202)
    def counterfactual(
        body: CounterfactualRequest,
        user=Depends(current_user),
        key: str | None = Header(None, alias="Idempotency-Key"),
    ):
        get_prediction(body.prediction_id, user)
        return new_job("counterfactual", user, key, body.model_dump())

    @app.get("/api/v1/jobs")
    def jobs(user=Depends(current_user)):
        with transaction() as session:
            query = select(Job).order_by(Job.created_at.desc()).limit(100)
            if user.role == "analyst":
                query = query.where(Job.actor_id == user.id)
            return [row_dict(j) for j in session.scalars(query)]

    @app.get("/api/v1/jobs/{job_id}")
    def job_status(job_id: str, user=Depends(current_user)):
        with transaction() as session:
            job = session.get(Job, job_id)
            if not job:
                raise DomainError("job_not_found", "任务不存在", 404)
            if user.role == "analyst" and job.actor_id != user.id:
                raise DomainError("forbidden", "无权查看此任务", 403)
            return row_dict(job)

    @app.post("/api/v1/jobs/{job_id}/cancel")
    def cancel(job_id: str, user=Depends(current_user)):
        require_write(user)
        job_status(job_id, user)
        cancel_job(job_id)
        return job_status(job_id, user)

    @app.post("/api/v1/cases/{case_id}/reviews", status_code=201)
    def review(case_id: str, body: ReviewRequest, user=Depends(current_user)):
        require_write(user)
        get_case(case_id, user)
        prediction = get_prediction(body.prediction_id, user)
        if prediction.case_id != case_id:
            raise DomainError("prediction_mismatch", "复核引用了其他案例的预测", 409)
        with transaction() as session:
            latest = session.scalar(
                select(Prediction)
                .where(Prediction.case_id == case_id)
                .order_by(Prediction.created_at.desc())
                .limit(1)
            )
            if latest.id != prediction.id:
                raise DomainError("stale_prediction", "请复核案例的当前最新预测", 409)
            changed = session.execute(
                update(Case)
                .where(Case.id == case_id, Case.revision == body.expected_revision)
                .values(state=body.decision, revision=Case.revision + 1)
            )
            if changed.rowcount != 1:
                raise DomainError("revision_conflict", "案例已更新，请刷新后再提交复核", 409)
            record = Review(
                case_id=case_id,
                prediction_id=prediction.id,
                actor_id=user.id,
                decision=body.decision,
                comment=body.comment.strip(),
            )
            session.add(record)
            session.flush()
            session.add(
                AuditEvent(
                    case_id=case_id,
                    actor_id=user.id,
                    kind="review.saved",
                    data={"review_id": record.id, "prediction_id": prediction.id},
                )
            )
            return row_dict(record)

    @app.get("/api/v1/cases/{case_id}/trace")
    def trace(case_id: str, user=Depends(current_user)):
        case = get_case(case_id, user)
        with transaction() as session:
            predictions = session.scalars(select(Prediction).where(Prediction.case_id == case_id)).all()
            evidence = session.scalars(
                select(Evidence).where(Evidence.prediction_id.in_([p.id for p in predictions]))
            ).all()
            return {
                "case_id": case_id,
                "input_integrity": digest(case.input) == case.input_hash,
                "predictions": [
                    {
                        "id": p.id,
                        "model_id": p.model_id,
                        "snapshot_hash": p.snapshot_hash,
                        "integrity": digest(p.snapshot) == p.snapshot_hash,
                        "snapshot": p.snapshot,
                    }
                    for p in predictions
                ],
                "evidence": [
                    {"id": e.id, "integrity": digest(e.result) == e.checksum, "kind": e.kind}
                    for e in evidence
                ],
                "events": [
                    row_dict(e)
                    for e in session.scalars(
                        select(AuditEvent)
                        .where(AuditEvent.case_id == case_id)
                        .order_by(AuditEvent.created_at)
                    )
                ],
            }

    @app.post("/api/v1/cases/{case_id}/replay")
    def replay(case_id: str, body: dict, user=Depends(current_user)):
        require_write(user)
        case = get_case(case_id, user)
        prediction = get_prediction(str(body.get("prediction_id", "")), user)
        if prediction.case_id != case.id or digest(prediction.snapshot) != prediction.snapshot_hash:
            raise DomainError("snapshot_integrity", "案例关联或预测快照校验失败", 409)
        from mingjian.models import get_model, load_bundle

        model = get_model(prediction.model_id)
        if model.checksum != prediction.snapshot["model_checksum"]:
            raise DomainError("model_integrity", "冻结模型指纹不一致", 409)
        bundle = load_bundle(model)
        actual = float(bundle.probability(bundle.as_frame(prediction.snapshot["input"]))[0])
        difference = abs(actual - prediction.snapshot["probability"])
        result = {
            "prediction_id": prediction.id,
            "model_id": model.id,
            "replayed_probability": actual,
            "original_probability": prediction.snapshot["probability"],
            "absolute_difference": difference,
            "matches": difference <= 1e-7,
        }
        with transaction() as session:
            session.add(AuditEvent(case_id=case.id, actor_id=user.id, kind="replay.checked", data=result))
        return result

    @app.post("/api/v1/experiments", status_code=202)
    def experiment(
        body: ExperimentRequest,
        user=Depends(current_user),
        key: str | None = Header(None, alias="Idempotency-Key"),
    ):
        require_admin(user)
        from mingjian.models import get_model

        model = get_model(body.model_id)
        if body.suite == "final_evaluation" or body.profile == "research":
            if not body.confirm_protocol or not body.study_id:
                raise DomainError("protocol_not_frozen", "正式评估需要冻结研究编号并明确确认协议已冻结", 409)
            from mingjian.study import load_frozen_study

            study = load_frozen_study(body.study_id)
            if not any(
                m["id"] == model.id and m["checksum"] == model.checksum for m in study["models"].values()
            ):
                raise DomainError("study_model_mismatch", "此模型不属于冻结研究矩阵", 409)
        return new_job("experiment", user, key, body.model_dump())

    @app.get("/api/v1/experiments")
    def experiments(user=Depends(current_user)):
        with transaction() as session:
            return [
                {
                    **row_dict(e),
                    "summary": {
                        key: value
                        for key, value in e.summary.items()
                        if key not in {"rows", "diagnostic_rows"}
                    },
                }
                for e in session.scalars(select(Experiment).order_by(Experiment.created_at.desc()).limit(100))
            ]

    @app.get("/api/v1/experiments/{experiment_id}")
    def experiment_detail(experiment_id: str, user=Depends(current_user)):
        with transaction() as session:
            record = session.get(Experiment, experiment_id)
            if not record:
                raise DomainError("experiment_not_found", "实验记录不存在", 404)
            return row_dict(record)

    @app.get("/api/v1/experiments/{experiment_id}/download")
    def experiment_download(experiment_id: str, user=Depends(current_user)):
        import io
        import zipfile

        from fastapi.responses import StreamingResponse

        with transaction() as session:
            experiment = session.get(Experiment, experiment_id)
            if not experiment:
                raise DomainError("experiment_not_found", "实验记录不存在", 404)
        path = (settings().root / experiment.path).resolve()
        if not path.is_relative_to((settings().root / "artifacts").resolve()):
            raise DomainError("invalid_artifact", "实验路径不合法", 409)
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
            for file in sorted(path.rglob("*")):
                if file.is_file() and file.suffix not in {".joblib", ".pt"}:
                    archive.write(file, file.relative_to(path).as_posix())
        data.seek(0)
        return StreamingResponse(
            data,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="experiment-{experiment_id}.zip"'},
        )

    @app.post("/api/v1/exports", status_code=202)
    def export(
        body: dict, user=Depends(current_user), key: str | None = Header(None, alias="Idempotency-Key")
    ):
        get_case(str(body.get("case_id", "")), user)
        return new_job("export", user, key, {"case_id": body["case_id"]})

    @app.get("/api/v1/exports/{job_id}/download")
    def download_export(job_id: str, user=Depends(current_user)):
        job = job_status(job_id, user)
        if job["kind"] != "export" or job["state"] != "succeeded":
            raise DomainError("export_not_ready", "导出包尚未就绪", 409)
        path = (settings().root / job["result"]["path"]).resolve()
        if not path.is_relative_to((settings().root / "artifacts/exports").resolve()):
            raise DomainError("invalid_artifact", "产物路径校验失败", 409)
        return FileResponse(path, media_type="application/zip", filename=path.name)

    dist = settings().root / "frontend/dist"
    if (dist / "assets").exists():
        app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str):
        if path.startswith("api/"):
            raise DomainError("not_found", "接口不存在", 404)
        index = dist / "index.html"
        if index.exists():
            return FileResponse(index, media_type="text/html")
        return Response("Frontend build not found. Run the project bootstrap/build command.", status_code=503)

    return app


app = create_app()
