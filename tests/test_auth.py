"""HTTP-тесты новой логики. SQLite используется только как тестовый двойник таблиц из инструкции.

В production auth.connect_existing работает только с PostgreSQL. Эти тесты не проверяют
исполнение PostgreSQL-специфичного SQL/типов на настоящем сервере.
"""
from datetime import datetime, timedelta, timezone
import sqlite3
import time
from types import SimpleNamespace

import bcrypt
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

import api.app as app_module
from api.deps import require_permission
from api.jobs import JobManager
from core import auth, audit, permissions
from core.config import load_settings
from scripts.create_user import create_user

PASSWORD = "a-long-test-password"


class TestConnection:
    __test__ = False

    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.create_function("strpos", 2, lambda text, sub: text.find(sub) + 1)

    def execute(self, sql, params=()):
        # SQLite test double: PostgreSQL JSONB and INET casts are not real SQLite types.
        sql = sql.replace("CAST(? AS jsonb)", "?").replace("CAST(? AS inet)", "?")
        params = tuple(p.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if isinstance(p, datetime) else p for p in params)
        return self.conn.execute(sql, params)

    def __getattr__(self, name):
        return getattr(self.conn, name)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.delenv("DOCANALYZER_DATABASE_URL", raising=False)
    path = tmp_path / "test-auth.sqlite"
    conn = TestConnection(path)
    conn.executescript("""
        CREATE TABLE users (id INTEGER PRIMARY KEY, login TEXT UNIQUE NOT NULL, full_name TEXT NOT NULL,
            email TEXT UNIQUE, password_hash TEXT, is_active BOOLEAN NOT NULL DEFAULT TRUE,
            last_login_at TIMESTAMP, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE sessions (id INTEGER PRIMARY KEY, user_id INT REFERENCES users(id), client_id INT,
            token_hash TEXT UNIQUE NOT NULL, expires_at TIMESTAMP NOT NULL, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, ip TEXT);
        CREATE TABLE projects (id INTEGER PRIMARY KEY, name TEXT, description TEXT, archived_at TIMESTAMP);
        CREATE TABLE roles (id INTEGER PRIMARY KEY, code TEXT UNIQUE, description TEXT);
        CREATE TABLE permissions (id INTEGER PRIMARY KEY, code TEXT UNIQUE);
        CREATE TABLE project_members (project_id INT REFERENCES projects(id), user_id INT REFERENCES users(id),
            role_id INT REFERENCES roles(id), PRIMARY KEY(project_id,user_id));
        CREATE TABLE role_permissions (role_id INT REFERENCES roles(id), permission_id INT REFERENCES permissions(id),
            PRIMARY KEY(role_id,permission_id));
        CREATE TABLE audit_log (id INTEGER PRIMARY KEY, project_id INT REFERENCES projects(id), user_id INT REFERENCES users(id),
            action TEXT, entity TEXT, entity_id INT, old_value TEXT, new_value TEXT, at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, ip TEXT);
        INSERT INTO projects(id,name) VALUES (10,'Alpha'),(20,'Beta');
        INSERT INTO roles VALUES (1,'viewer','Чтение'),(2,'analyst','Анализ'),(3,'admin','Администратор проекта');
        INSERT INTO permissions VALUES (1,'read'),(2,'write');
        INSERT INTO role_permissions VALUES (1,1),(2,2);
    """)
    digest = auth.hash_password(PASSWORD)
    conn.executemany("INSERT INTO users (id,login,full_name,password_hash,is_active) VALUES (?,?,?,?,?)", [
        (1,"alice","Alice",digest,True),(2,"bob","Bob",digest,True),(3,"inactive","Inactive",digest,False),
        (4,"nopass","No password",None,True),(5,"bad-hash","Bad hash","not-a-hash",True)])
    conn.executemany("INSERT INTO project_members VALUES (?,?,?)", [(10,1,1),(20,1,2),(10,2,3)])
    conn.commit()
    conn.close()
    connect = lambda: TestConnection(path)
    settings = load_settings({"database": {"url": "postgresql://test.invalid/db"},
                              "auth": {"mode": "required", "legacy_operator_login": "alice"},
                              "paths": {"data_dir": str(tmp_path), "output_dir": str(tmp_path)}})
    monkeypatch.setattr(app_module, "connect_existing", lambda _: connect())
    monkeypatch.setattr(app_module, "check_schema", lambda _: None)
    state = SimpleNamespace(settings=settings, jobs=JobManager(), connect=connect, llm_or_none=lambda: None)
    monkeypatch.setattr(app_module, "AppState", lambda *_: state)
    app = app_module.create_app(settings)
    # Проверяем будущую зависимость RBAC на отдельном тестовом маршруте.
    # StaticFiles смонтирован последним и перехватывает неизвестные маршруты.
    from fastapi.routing import APIRouter
    r = APIRouter()
    @r.get("/api/test/project/{project_id}")
    def protected(member=Depends(require_permission("read"))):
        return member
    app.include_router(r)
    app.router.routes.insert(0, app.router.routes.pop())
    with TestClient(app, base_url="https://testserver") as client:
        yield client, connect, app, tmp_path


def sign_in(client, login="alice", password=PASSWORD):
    return client.post("/api/auth/login", json={"login": login, "password": password})


def test_login_session_and_profile(setup):
    client, connect, _, _ = setup
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/jobs/current").status_code == 401
    r = sign_in(client)
    assert r.status_code == 200, r.text
    user = r.json()
    assert user["login"] == "alice" and user["last_login_at"]
    assert "password_hash" not in user and "token_hash" not in user
    assert user["projects"][0]["role"]["code"] == "viewer"
    assert user["projects"][0]["permissions"] == ["read"]
    assert user["projects"][1]["permissions"] == ["write"]
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie and "SameSite=lax" in cookie and "Path=/api" in cookie
    assert r.headers["cache-control"] == "no-store"
    token = client.cookies.get(auth.COOKIE)
    c = connect()
    row = c.execute("SELECT * FROM sessions").fetchone()
    assert row["token_hash"] == auth.token_hash(token) and row["token_hash"] != token
    assert row["client_id"] is None
    assert c.execute("SELECT last_login_at FROM users WHERE id=1").fetchone()[0]
    c.close()
    assert client.get("/api/auth/me").json() == user
    assert client.get("/api/jobs/current").status_code == 200


@pytest.mark.parametrize("username,password", [("unknown",PASSWORD),("alice","wrong"),("inactive",PASSWORD),
                                                  ("nopass",PASSWORD),("bad-hash",PASSWORD)])
def test_invalid_credentials(setup, username, password):
    client, connect, _, _ = setup
    r = sign_in(client, username, password)
    assert r.status_code == 401 and r.json()["detail"] == "Неверный логин или пароль"
    assert "set-cookie" not in r.headers
    c = connect()
    assert c.execute("SELECT count(*) FROM sessions").fetchone()[0] == 0
    assert c.execute("SELECT count(*) FROM users WHERE last_login_at IS NOT NULL").fetchone()[0] == 0
    c.close()


@pytest.mark.parametrize("version", ["2a", "2b", "2y"])
def test_legacy_bcrypt_password_is_upgraded_on_login(setup, version):
    client, connect, _, _ = setup
    c = connect()
    bcrypt_hash = bcrypt.hashpw(PASSWORD.encode("utf-8"), bcrypt.gensalt()).decode("ascii")
    bcrypt_hash = f"${version}${bcrypt_hash[4:]}"
    c.execute("UPDATE users SET password_hash=? WHERE id=1", (bcrypt_hash,))
    c.commit()
    c.close()

    response = sign_in(client)
    assert response.status_code == 200, response.text
    c = connect()
    upgraded_hash = c.execute("SELECT password_hash FROM users WHERE id=1").fetchone()[0]
    assert upgraded_hash.startswith("$argon2id$")
    c.close()
    assert sign_in(client, password="wrong").status_code == 401


def test_rotation_logout_and_replay(setup):
    client, _, _, _ = setup
    assert sign_in(client).status_code == 200
    first = client.cookies.get(auth.COOKIE)
    assert sign_in(client).status_code == 200
    second = client.cookies.get(auth.COOKIE)
    assert first != second
    with TestClient(client.app, base_url="https://testserver") as replay:
        assert replay.get("/api/auth/me", headers={"Cookie":f"{auth.COOKIE}={first}"}).status_code == 401
        assert client.post("/api/auth/logout").status_code == 204
        assert replay.get("/api/auth/me", headers={"Cookie":f"{auth.COOKIE}={second}"}).status_code == 401
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/auth/me").status_code == 401


def test_expiration_and_deactivation(setup):
    client, connect, _, _ = setup
    assert sign_in(client).status_code == 200
    c = connect()
    c.execute("UPDATE sessions SET expires_at=?", (datetime.now(timezone.utc)-timedelta(days=1),))
    c.commit()
    assert client.get("/api/auth/me").status_code == 401
    assert sign_in(client).status_code == 200
    c.execute("UPDATE users SET is_active=FALSE WHERE id=1")
    c.commit()
    c.close()
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/jobs/current").status_code == 401


def test_csrf_secure_transport_and_invalid_body(setup):
    client, _, app, _ = setup
    payload = {"login":"alice","password":PASSWORD}
    assert client.post("/api/auth/login", json=payload, headers={"Origin":"https://evil.example"}).status_code == 403
    assert client.post("/api/auth/login", json=payload, headers={"Sec-Fetch-Site":"cross-site"}).status_code == 403
    bad = client.post("/api/auth/login", json={"login":"alice","password":["super-secret"]})
    assert bad.status_code == 422 and "super-secret" not in bad.text
    assert sign_in(client).status_code == 200
    assert client.post("/api/auth/logout", headers={"Origin":"https://evil.example"}).status_code == 403
    assert client.get("/api/auth/me").status_code == 200
    with TestClient(app, base_url="http://remote.example") as insecure:
        assert sign_in(insecure).status_code == 403
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 12345)) as local:
        r = sign_in(local)
        assert r.status_code == 200 and "Secure" not in r.headers["set-cookie"]


def test_rate_limit(setup):
    client, _, _, _ = setup
    for _ in range(10):
        assert sign_in(client, password="wrong").status_code == 401
    assert sign_in(client).status_code == 429


def test_project_permissions_and_legacy_gate(setup):
    client, connect, _, _ = setup
    assert sign_in(client).status_code == 200
    assert client.get("/api/test/project/10").status_code == 200
    assert client.get("/api/test/project/20").status_code == 403
    assert client.get("/api/test/project/30").status_code == 403
    c = connect()
    assert not permissions.has_permission(c, 2, 10, "read")  # даже admin не получает невыданные права
    c.close()
    assert sign_in(client, "bob").status_code == 200
    assert client.get("/api/jobs/current").status_code == 403
    assert client.get("/api/test/project/10").status_code == 403


def test_history_search_stats_and_privacy(setup):
    client, connect, _, _ = setup
    c = connect()
    audit.record(c, 1, "web.report.docx", "report", target="my-report.docx")
    audit.record(c, 1, "web.analysis.extraction", "analysis", status="error")
    audit.record(c, 2, "web.report.xlsx", "report", target="SECRET.xlsx")
    audit.record(c, 1, "web.report.docx", "report", target="foreign-project", project_id=20)
    c.execute("DELETE FROM project_members WHERE project_id=20 AND user_id=1")
    c.commit()
    c.close()
    assert client.get("/api/profile/history").status_code == 401
    assert sign_in(client).status_code == 200
    data = client.get("/api/profile/history").json()
    assert data["total"] == 2 and len(data["items"]) == 2
    assert "SECRET" not in str(data) and "foreign-project" not in str(data)
    assert all("new_value" not in row and "ip" not in row for row in data["items"])
    assert client.get("/api/profile/history?type=report&q=my-report").json()["total"] == 1
    assert client.get("/api/profile/history?q=Извлечение").json()["total"] == 1
    assert client.get("/api/profile/history?limit=1&offset=1").json()["total"] == 2
    assert len(client.get("/api/profile/history?limit=1&offset=1").json()["items"]) == 1
    assert client.get("/api/profile/history?type=invalid").status_code == 422
    assert client.get("/api/profile/stats").json() == {"total":2,"files":0,"analysis":1,"report":1,"reports_generated":1}


def test_audit_actual_background_result(setup, monkeypatch):
    client, connect, app, tmp_path = setup
    from api.routers import archive
    src = tmp_path / "archive.zip"
    src.write_bytes(b"not a real archive: pipeline mocked")
    monkeypatch.setattr(archive.pipeline, "run_all", lambda *a, **k: SimpleNamespace(skipped=[], added=2))
    assert sign_in(client).status_code == 200
    r = client.post("/api/archive/process", json={"path":str(src)})
    assert r.status_code == 202, r.text
    job_id = r.json()["id"]
    for _ in range(100):
        if client.get(f"/api/jobs/{job_id}").json()["state"] != "running":
            break
        time.sleep(.02)
    assert client.get(f"/api/jobs/{job_id}").json()["state"] == "done"
    items = client.get("/api/profile/history").json()["items"]
    assert len(items) == 1 and items[0]["status"] == "done" and items[0]["target"] == "archive.zip"
    def fail(*a, **k):
        raise RuntimeError("sensitive error details")
    monkeypatch.setattr(archive.pipeline, "run_all", fail)
    job_id = client.post("/api/archive/process", json={"path":str(src)}).json()["id"]
    for _ in range(100):
        if client.get(f"/api/jobs/{job_id}").json()["state"] != "running":
            break
        time.sleep(.02)
    items = client.get("/api/profile/history").json()["items"]
    assert len(items) == 2 and items[0]["status"] == "error"
    assert "sensitive error details" not in str(items)


def test_create_user_explicit_project_role(setup):
    _, connect, _, _ = setup
    c = connect()
    user_id = create_user(c, login="new", full_name="New User", email=None, password=PASSWORD,
                          project_id=10, role_code="viewer")
    c.commit()
    assert permissions.has_permission(c, user_id, 10, "read")
    assert not permissions.has_permission(c, user_id, 20, "read")
    c.close()


def test_configuration_never_silently_disables_auth(monkeypatch):
    monkeypatch.delenv("DOCANALYZER_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError):
        auth.AuthConfig.from_settings(load_settings({"database":{"url":""},"auth":{"mode":"required"}}))
    with pytest.raises(RuntimeError):
        auth.AuthConfig.from_settings(load_settings({"database":{"url":"postgresql://test/db"},"auth":{"mode":"legacy_local"}}))
