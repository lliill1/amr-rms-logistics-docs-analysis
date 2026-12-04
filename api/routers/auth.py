"""Вход, выход и данные текущего пользователя."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr

from core import auth, audit, permissions
from ..deps import get_auth_conn, get_current_user

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    login: str = Field(min_length=1, max_length=255)
    password: SecretStr = Field(min_length=1, max_length=1024)


def _profile(conn, user: dict) -> dict:
    return {**user, "projects": permissions.projects_for_user(conn, user["id"])}


def _ip(request):
    return auth.normalize_ip(request.client.host if request.client else None)


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response, conn=Depends(get_auth_conn)):
    cfg = request.app.state.auth_config
    if not request.app.state.login_limiter.allow(_ip(request) or "unknown"):
        raise HTTPException(429, "Слишком много попыток входа", headers={"Retry-After": "60"})
    result = auth.login(conn, body.login, body.password.get_secret_value(), cfg.ttl_seconds, _ip(request))
    if result is None:
        raise HTTPException(401, "Неверный логин или пароль")
    user, token = result
    # При успешном повторном входе старый токен этого браузера аннулируется.
    auth.revoke_session(conn, request.cookies.get(auth.COOKIE))
    auth.purge_expired_sessions(conn)
    audit.record(conn, user["id"], "web.auth.login", "user", ip=_ip(request))
    result = _profile(conn, user)
    conn.commit()
    response.set_cookie(auth.COOKIE, token, max_age=cfg.ttl_seconds, httponly=True,
                        secure=request.url.scheme == "https", samesite="lax", path="/api")
    return result


@router.post("/logout", status_code=204, response_class=Response)
def logout(request: Request, conn=Depends(get_auth_conn)):
    token = request.cookies.get(auth.COOKIE)
    user = auth.current_user(conn, token)
    auth.revoke_session(conn, token)
    if user:
        audit.record(conn, user["id"], "web.auth.logout", "user", ip=_ip(request))
    conn.commit()
    response = Response(status_code=204)
    response.delete_cookie(auth.COOKIE, path="/api", httponly=True,
                           secure=request.url.scheme == "https", samesite="lax")
    return response


@router.get("/me")
def me(user=Depends(get_current_user), conn=Depends(get_auth_conn)):
    return _profile(conn, user)
