"""Личная история и статистика; идентификатор пользователя берётся из сессии."""
from typing import Literal

from fastapi import APIRouter, Depends, Query

from core import audit
from ..deps import get_auth_conn, get_current_user

router = APIRouter(prefix="/profile", tags=["profile"])


@router.get("/history")
def history(type: Literal["all", "files", "analysis", "report"] = "all",
            q: str = Query(default="", max_length=200), limit: int = Query(default=50, ge=1, le=100),
            offset: int = Query(default=0, ge=0), user=Depends(get_current_user), conn=Depends(get_auth_conn)):
    return audit.history(conn, user["id"], type, q.strip(), limit, offset)


@router.get("/stats")
def stats(user=Depends(get_current_user), conn=Depends(get_auth_conn)):
    return audit.stats(conn, user["id"])
