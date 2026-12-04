"""RBAC в контексте явно указанного проекта, без наследования ролей."""
from core.db import one, rows


def projects_for_user(conn, user_id: int) -> list[dict]:
    projects = rows(conn, """SELECT p.id, p.name, p.description, p.archived_at,
        r.code AS role_code, r.description AS role_description
        FROM project_members pm JOIN projects p ON p.id = pm.project_id
        JOIN roles r ON r.id = pm.role_id WHERE pm.user_id = ? ORDER BY p.name, p.id""", (user_id,))
    grants = rows(conn, """SELECT pm.project_id, pe.code FROM project_members pm
        JOIN role_permissions rp ON rp.role_id = pm.role_id
        JOIN permissions pe ON pe.id = rp.permission_id WHERE pm.user_id = ? ORDER BY pe.code""", (user_id,))
    by_project = {}
    for grant in grants:
        by_project.setdefault(grant["project_id"], []).append(grant["code"])
    for p in projects:
        p["role"] = {"code": p.pop("role_code"), "description": p.pop("role_description")}
        p["permissions"] = by_project.get(p["id"], [])
    return projects


def project_member(conn, user_id: int, project_id: int) -> dict | None:
    return one(conn, """SELECT pm.project_id, pm.user_id, r.code AS role_code
        FROM project_members pm JOIN roles r ON r.id = pm.role_id
        WHERE pm.user_id = ? AND pm.project_id = ?""", (user_id, project_id))


def has_permission(conn, user_id: int, project_id: int, permission_code: str) -> bool:
    result = one(conn, """SELECT EXISTS (SELECT 1 FROM project_members pm
        JOIN role_permissions rp ON rp.role_id = pm.role_id
        JOIN permissions p ON p.id = rp.permission_id
        WHERE pm.user_id = ? AND pm.project_id = ? AND p.code = ?) AS allowed""",
                 (user_id, project_id, permission_code))
    return bool(result and result["allowed"])
