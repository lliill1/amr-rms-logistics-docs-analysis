"""Local-only integration harness. No AppState, migrations or mocked responses."""
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from core.config import load_settings
from core.auth import AuthConfig, check_schema, connect_existing
from api.routers import auth, profile
from api.security import LoginLimiter, allowed_origin, allowed_transport

settings = load_settings()
app = FastAPI(title="DocAnalyzer — isolated auth test", docs_url="/api/docs", openapi_url="/api/openapi.json")
app.state.auth_config = AuthConfig.from_settings(settings)
if app.state.auth_config.mode != "required":
    raise RuntimeError("The test requires PostgreSQL and auth.mode=required")
app.state.auth_connect = lambda: connect_existing(settings)
app.state.login_limiter = LoginLimiter()
conn = app.state.auth_connect()
try:
    check_schema(conn)
finally:
    conn.close()

@app.middleware("http")
async def security(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        if not allowed_transport(request) or not allowed_origin(request):
            return JSONResponse({"detail": "Недопустимый источник или транспорт"}, status_code=403, headers={"Cache-Control": "no-store"})
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response

@app.exception_handler(RequestValidationError)
async def validation(request: Request, exc: RequestValidationError):
    if request.url.path.rstrip("/") == "/api/auth/login":
        return JSONResponse({"detail": "Некорректный логин или пароль"}, status_code=422)
    return await request_validation_exception_handler(request, exc)

app.include_router(auth.router, prefix="/api")
app.include_router(profile.router, prefix="/api")

@app.get("/auth-test", response_class=HTMLResponse, include_in_schema=False)
def test_page():
    return """<!doctype html><html lang="ru"><meta charset="utf-8"><title>Проверка Auth API</title>
    <style>body{font:16px system-ui;max-width:780px;margin:40px auto;padding:0 16px}input,button,select{font:inherit;padding:8px;margin:4px}pre{white-space:pre-wrap;background:#eee;color:#222;padding:16px;border-radius:8px}label{display:block}</style>
    <h1>Проверка авторизации и профиля</h1><p>Тестовая страница: настоящий HTTP-клиент web/js/api.js и реальная PostgreSQL. Не основной интерфейс.</p>
    <form id="login"><label>Логин <input id="user" autocomplete="username" required></label><label>Пароль <input id="pass" type="password" autocomplete="current-password" required></label><button>Войти</button></form>
    <button id="me">Профиль</button><button id="stats">Статистика</button><button id="logout">Выйти</button>
    <p><select id="type"><option>all</option><option>files</option><option>analysis</option><option>report</option></select><input id="q" placeholder="Поиск"><button id="history">История</button></p><pre id="out" aria-live="polite"></pre>
    <script type="module">
    import { api } from '/js/api.js';
    const el = id => document.getElementById(id);
    async function run(label, fn) { try { const data = await fn(); el('out').textContent = label + '\\n' + JSON.stringify(data, null, 2); } catch(e) { el('out').textContent = label + '\\nHTTP ' + e.status + ': ' + e.message; } }
    el('login').onsubmit = async e => { e.preventDefault(); const password = el('pass').value; el('pass').value = ''; await run('POST /api/auth/login', () => api.post('/auth/login', {login:el('user').value,password})); };
    el('me').onclick = () => run('GET /api/auth/me', () => api.get('/auth/me'));
    el('stats').onclick = () => run('GET /api/profile/stats', () => api.get('/profile/stats'));
    el('history').onclick = () => run('GET /api/profile/history', () => api.get('/profile/history', {type:el('type').value,q:el('q').value}));
    el('logout').onclick = () => run('POST /api/auth/logout (null = 204)', () => api.post('/auth/logout'));
    el('me').click();
    </script></html>"""

app.mount("/", StaticFiles(directory=Path(__file__).resolve().parent / "web", html=True), name="web")

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8501)
