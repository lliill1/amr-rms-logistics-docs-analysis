"""Привязка аудита к завершению операций существующего однопользовательского API."""
from __future__ import annotations

import logging
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable, Any

from fastapi import Depends, Request

from core import audit, auth
from .deps import get_legacy_user

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class AuditActor:
    user_id: int
    ip: str | None
    connect: Callable[[], Any]


def get_audit_actor(request: Request, user=Depends(get_legacy_user)) -> AuditActor | None:
    if user is None:
        return None
    return AuditActor(user["id"], auth.normalize_ip(request.client.host if request.client else None),
                      request.app.state.auth_connect)


def record(actor: AuditActor | None, action: str, target: str = "", status: str = "done"):
    if actor is None:
        return
    try:
        conn = actor.connect()
        try:
            audit.record(conn, actor.user_id, action, audit.EVENTS[action][2], status=status, target=target, ip=actor.ip)
            conn.commit()
        finally:
            conn.close()
    except Exception:
        # Бизнес-операция уже могла завершиться и сделать commit. Не подменяем её результат ошибкой аудита.
        log.error("Не удалось записать событие %s для пользователя %s", action, actor.user_id)


@contextmanager
def operation(actor, action, target=""):
    try:
        yield
    except Exception:
        record(actor, action, target, "error")
        raise
    else:
        record(actor, action, target)


def wrap_job(actor, action, fn, target=""):
    def run(progress):
        with operation(actor, action, target):
            return fn(progress)
    return run
