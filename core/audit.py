"""События веб-приложения и выборка личной истории. Коды не являются матрицей прав."""
from __future__ import annotations

import json
from core.db import one, rows

# Явный список событий, которые безопасно отдавать в личный журнал.
EVENTS = {
    "web.archive.upload": ("files", "Загрузка архива", "archive"),
    "web.archive.process": ("files", "Обработка архива", "archive"),
    "web.analysis.embeddings": ("analysis", "Построение эмбеддингов", "analysis"),
    "web.analysis.extraction": ("analysis", "Извлечение фактов", "analysis"),
    "web.report.docx": ("report", "Формирование отчёта Word", "report"),
    "web.report.xlsx": ("report", "Формирование отчёта Excel", "report"),
    "web.report.diagrams": ("report", "Формирование архива схем", "report"),
}


def record(conn, user_id: int, action: str, entity: str, *, status: str = "done",
           target: str = "", ip: str | None = None, project_id: int | None = None):
    if status not in ("done", "error"):
        raise ValueError("Неизвестный статус события")
    conn.execute("""INSERT INTO audit_log (user_id, project_id, action, entity, new_value, ip)
        VALUES (?, ?, ?, ?, CAST(? AS jsonb), CAST(? AS inet))""",
                 (user_id, project_id, action, entity, json.dumps({"status": status, "target": target[:512]}, ensure_ascii=False), ip))


def _scope(user_id: int, codes: list[str]):
    # Только собственные известные события. Для будущих проектных записей требуется текущее членство.
    return ("user_id = ? AND action IN (" + ",".join("?" for _ in codes) + ") AND "
            "(project_id IS NULL OR EXISTS (SELECT 1 FROM project_members pm "
            "WHERE pm.user_id = audit_log.user_id AND pm.project_id = audit_log.project_id))", [user_id, *codes])


def history(conn, user_id: int, category: str, q: str, limit: int, offset: int) -> dict:
    codes = [k for k, v in EVENTS.items() if category == "all" or v[0] == category]
    if not codes:
        return {"total": 0, "items": [], "limit": limit, "offset": offset}
    where, params = _scope(user_id, codes)
    if q:
        matching = [k for k in codes if q.casefold() in (k + " " + EVENTS[k][1]).casefold()]
        where += " AND (strpos(lower(coalesce(new_value ->> 'target', '')), lower(?)) > 0"
        params.append(q)
        if matching:
            where += " OR action IN (" + ",".join("?" for _ in matching) + ")"
            params.extend(matching)
        where += ")"
    total = one(conn, "SELECT count(*) AS n FROM audit_log WHERE " + where, tuple(params))["n"]
    items = rows(conn, """SELECT id, project_id, action, at,
        new_value ->> 'status' AS status, new_value ->> 'target' AS target
        FROM audit_log WHERE """ + where + " ORDER BY at DESC, id DESC LIMIT ? OFFSET ?", (*params, limit, offset))
    for item in items:
        item["type"], item["title"], _ = EVENTS[item["action"]]
        item["status"] = item["status"] if item["status"] in ("done", "error") else "unknown"
        item["target"] = (item["target"] or "")[:512]
    return {"total": total, "items": items, "limit": limit, "offset": offset}


def stats(conn, user_id: int) -> dict:
    where, params = _scope(user_id, list(EVENTS))
    result = {"total": 0, "files": 0, "analysis": 0, "report": 0, "reports_generated": 0}
    for r in rows(conn, """SELECT action, count(*) AS n,
            sum(CASE WHEN new_value ->> 'status' = 'done' THEN 1 ELSE 0 END) AS completed
            FROM audit_log WHERE """ + where + " GROUP BY action", tuple(params)):
        category = EVENTS[r["action"]][0]
        result[category] += r["n"]
        result["total"] += r["n"]
        if category == "report":
            result["reports_generated"] += r["completed"]
    return result
