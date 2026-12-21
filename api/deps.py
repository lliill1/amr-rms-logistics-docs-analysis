from __future__ import annotations

from fastapi import Depends, HTTPException, Request

from core import auth, permissions
from core.db import one

from .state import AppState


def get_state(request: Request) -> AppState:
    return request.app.state.core


def get_conn(request: Request):
    conn = request.app.state.core.connect()
    try:
        yield conn
    finally:
        conn.close()


def reject_nulls(data: dict, keys: tuple[str, ...]) -> None:
    """Для обязательных полей явный null недопустим (поле можно не передавать, но нельзя обнулить)."""
    bad = [k for k in keys if k in data and data[k] is None]
    if bad:
        raise HTTPException(422, f"Поле не может быть пустым: {', '.join(bad)}")


# Авторизация отделена от подключения к старой прикладной схеме.
def get_auth_conn(request: Request):
    if request.app.state.auth_config.mode != "required":
        raise HTTPException(503, "Авторизация недоступна в локальном режиме SQLite")
    conn = request.app.state.auth_connect()
    try:
        yield conn
    finally:
        conn.close()


def get_current_user(request: Request, conn=Depends(get_auth_conn)) -> dict:
    user = auth.current_user(conn, request.cookies.get(auth.COOKIE))
    if user is None:
        raise HTTPException(401, "Требуется авторизация")
    return user


def get_legacy_user(request: Request) -> dict | None:
    """Доступ к общему архиву: legacy-оператор или участник явно выбранного пилотного проекта."""
    cfg = request.app.state.auth_config
    if cfg.mode == "legacy_local":
        return None
    conn = request.app.state.auth_connect()
    try:
        user = auth.current_user(conn, request.cookies.get(auth.COOKIE))
        if user is None:
            raise HTTPException(401, "Требуется авторизация")
        if cfg.legacy_operator_login and user["login"] == cfg.legacy_operator_login:
            return user
        project_id = request.app.state.core.settings.get("auth.pilot_project_id")
        if type(project_id) is int and project_id > 0:
            project = one(conn, "SELECT id FROM projects WHERE id = ? AND archived_at IS NULL", (project_id,))
            if project and permissions.has_permission(conn, user["id"], project_id, "pilot.workspace.full"):
                return user
        raise HTTPException(403, "Нет доступа к рабочему разделу пилотного проекта")
    finally:
        conn.close()


def get_project_member(project_id: int, user=Depends(get_current_user), conn=Depends(get_auth_conn)):
    if project_id <= 0:
        raise HTTPException(422, "project_id должен быть положительным")
    member = permissions.project_member(conn, user["id"], project_id)
    if member is None:
        raise HTTPException(403, "Нет доступа к проекту")
    return member


def require_permission(permission_code: str):
    """Для будущих маршрутов с project_id; нет разрешения в БД — отказ."""
    def check(member=Depends(get_project_member), conn=Depends(get_auth_conn)):
        if not permissions.has_permission(conn, member["user_id"], member["project_id"], permission_code):
            raise HTTPException(403, "Недостаточно прав")
        return member
    return check


def require_heavy_jobs(request: Request) -> None:
    """Server policy: reject before file writes or starting background work."""
    if not request.app.state.core.settings.get("server.heavy_jobs", True):
        raise HTTPException(403, "Тяжёлые операции отключены настройками сервера")
