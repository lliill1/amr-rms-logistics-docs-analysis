"""Аутентификация на существующих таблицах PostgreSQL. Никакого DDL."""
from __future__ import annotations

import hashlib
import ipaddress
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import bcrypt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from core.db import one, rows

COOKIE = "docanalyzer_session"
PASSWORD_HASHER = PasswordHasher()  # Argon2id
_DUMMY_HASH = PASSWORD_HASHER.hash(secrets.token_urlsafe(32))
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43}\Z")
USER_FIELDS = "id, login, full_name, email, is_active, last_login_at, created_at"


@dataclass(frozen=True)
class AuthConfig:
    mode: str
    ttl_seconds: int
    legacy_operator_login: str

    @classmethod
    def from_settings(cls, settings):
        mode = settings.get("auth.mode", "required")
        url = settings.database_url
        ttl = settings.get("auth.session_ttl_seconds", 86400)
        operator = settings.get("auth.legacy_operator_login", "")
        if type(ttl) is not int or not 60 <= ttl <= 30 * 86400:
            raise RuntimeError("auth.session_ttl_seconds должен быть от 60 до 2592000")
        if not isinstance(operator, str):
            raise RuntimeError("auth.legacy_operator_login должен быть строкой")
        if mode == "required":
            if not url or not url.lower().startswith(("postgresql://", "postgres://")):
                raise RuntimeError("Для auth.mode=required задайте DOCANALYZER_DATABASE_URL (PostgreSQL)")
        elif mode == "legacy_local":
            if url:
                raise RuntimeError("Режим legacy_local допустим только для локального SQLite")
        else:
            raise RuntimeError("Неизвестный auth.mode")
        return cls(mode, ttl, operator)

def connect_existing(settings):
    """Подключение через общий пул (core.db.connect). Схема уже проверена при создании пула."""
    from core.db import connect

    url = settings.database_url
    if not url or not url.lower().startswith(("postgresql://", "postgres://")):
        raise RuntimeError("Необходимо подключение к PostgreSQL")
    return connect(url)


def check_schema(conn):
    """Проверяем наличие используемых столбцов, не изменяем схему."""
    required = {
        # Не допускаем автоматическое создание старой прикладной схемы при запуске API.
        "documents": {"id"},
        "users": set(USER_FIELDS.split(", ")) | {"password_hash"},
        "sessions": {"id", "user_id", "client_id", "token_hash", "expires_at", "created_at", "ip"},
        "projects": {"id", "name", "description", "archived_at"},
        "project_members": {"project_id", "user_id", "role_id"},
        "roles": {"id", "code", "description"},
        "permissions": {"id", "code"},
        "role_permissions": {"role_id", "permission_id"},
        "audit_log": {"id", "user_id", "project_id", "action", "entity", "entity_id", "new_value", "at", "ip"},
    }
    available = {}
    for r in rows(conn, "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = current_schema()"):
        available.setdefault(r["table_name"], set()).add(r["column_name"])
    missing = [f"{table}.{col}" for table, cols in required.items() for col in sorted(cols - available.get(table, set()))]
    if missing:
        raise RuntimeError("Отсутствуют столбцы схемы авторизации: " + ", ".join(missing))


def hash_password(password: str) -> str:
    return PASSWORD_HASHER.hash(password)


def _is_bcrypt_hash(stored_hash: str | None) -> bool:
    return isinstance(stored_hash, str) and stored_hash.startswith(("$2a$", "$2b$", "$2y$"))


def verify_password(password: str, stored_hash: str | None) -> bool:
    # Не выдаём существование логина быстрым ответом для отсутствующей записи.
    if _is_bcrypt_hash(stored_hash):
        try:
            PASSWORD_HASHER.verify(_DUMMY_HASH, password)
        except VerificationError:
            pass
        password_bytes = password.encode("utf-8")
        if len(password_bytes) > 72:
            return False
        try:
            return bcrypt.checkpw(password_bytes, stored_hash.encode("ascii"))
        except ValueError:
            return False
    try:
        ok = PASSWORD_HASHER.verify(stored_hash or _DUMMY_HASH, password)
        return bool(stored_hash and ok)
    except (VerificationError, InvalidHashError):
        return False


def token_hash(token: str | None) -> str | None:
    if not token or not _TOKEN_RE.fullmatch(token):
        return None
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def normalize_ip(value: str | None) -> str | None:
    try:
        return str(ipaddress.ip_address(value)) if value else None
    except ValueError:
        return None


def login(conn, username: str, password: str, ttl_seconds: int, ip: str | None):
    """Возвращает (пользователь, токен) или None. Коммит выполняет вызывающий код."""
    user = one(conn, f"SELECT {USER_FIELDS}, password_hash FROM users WHERE login = ?", (username,))
    stored = user["password_hash"] if user else None
    valid = verify_password(password, stored)
    if not valid or not user or not user["is_active"]:
        return None
    # Повторно проверяем активность и неизменность пароля при конкурентном обновлении.
    needs_rehash = _is_bcrypt_hash(stored) or PASSWORD_HASHER.check_needs_rehash(stored)
    new_hash = hash_password(password) if needs_rehash else stored
    updated = one(conn, f"""UPDATE users SET last_login_at = CURRENT_TIMESTAMP, password_hash = ?
        WHERE id = ? AND is_active = TRUE AND password_hash = ? RETURNING {USER_FIELDS}""",
                  (new_hash, user["id"], stored))
    if not updated:
        return None
    token = secrets.token_urlsafe(32)
    expires = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
    conn.execute("INSERT INTO sessions (user_id, token_hash, expires_at, ip) VALUES (?, ?, ?, CAST(? AS inet))",
                 (user["id"], token_hash(token), expires, ip))
    return updated, token


def current_user(conn, token: str | None) -> dict | None:
    digest = token_hash(token)
    if digest is None:
        return None
    fields = ", ".join("u." + f for f in USER_FIELDS.split(", "))
    return one(conn, f"""SELECT {fields} FROM sessions s JOIN users u ON u.id = s.user_id
        WHERE s.token_hash = ? AND s.expires_at > CURRENT_TIMESTAMP AND u.is_active = TRUE""", (digest,))


def revoke_session(conn, token: str | None) -> None:
    digest = token_hash(token)
    if digest:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (digest,))


def purge_expired_sessions(conn) -> int:
    return conn.execute("DELETE FROM sessions WHERE expires_at <= CURRENT_TIMESTAMP").rowcount
