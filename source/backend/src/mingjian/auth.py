import hashlib
import hmac
import secrets
import time

from fastapi import Request
from sqlalchemy import select

from mingjian.common import DomainError, atomic_json
from mingjian.config import settings
from mingjian.db import LoginSession, User, transaction


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    result = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000)
    return f"pbkdf2_sha256$600000${salt}${result.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        _, _, salt, _ = encoded.split("$")
        return hmac.compare_digest(hash_password(password, salt), encoded)
    except (ValueError, TypeError):
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def bootstrap_users() -> None:
    credentials = {}
    with transaction() as session:
        for username, role in (("admin", "admin"), ("analyst", "analyst"), ("auditor", "auditor")):
            if session.scalar(select(User).where(User.username == username)):
                continue
            password = secrets.token_urlsafe(15)
            session.add(User(username=username, password_hash=hash_password(password), role=role))
            credentials[username] = {"password": password, "role": role}
    if credentials:
        path = settings().root / ".runtime/credentials.json"
        if path.exists():
            import json

            credentials = {**json.loads(path.read_text(encoding="utf-8")), **credentials}
        atomic_json(path, credentials)


def current_user(request: Request) -> User:
    token = request.cookies.get("mingjian_v2_session", "")
    if not token:
        raise DomainError("unauthenticated", "请先登录工作台", 401)
    with transaction() as session:
        login = session.scalar(select(LoginSession).where(LoginSession.token_hash == token_hash(token)))
        if not login or login.expires_at <= time.time():
            raise DomainError("session_expired", "登录已失效，请重新登录", 401)
        user = session.get(User, login.user_id)
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if origin and origin not in settings().allowed_origins:
                raise DomainError("origin_rejected", "请求来源未获允许", 403)
            if not hmac.compare_digest(token_hash(request.headers.get("x-csrf-token", "")), login.csrf_hash):
                raise DomainError("csrf_rejected", "请求校验失效，请刷新页面", 403)
        if user is None:
            raise DomainError("unauthenticated", "用户不存在", 401)
        return user


def require_write(user: User) -> None:
    if user.role not in {"admin", "analyst"}:
        raise DomainError("forbidden", "当前角色仅有查看权限", 403)


def require_admin(user: User) -> None:
    if user.role != "admin":
        raise DomainError("forbidden", "此操作需要模型维护权限", 403)
