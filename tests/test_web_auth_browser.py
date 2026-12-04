"""Optional Chromium integration test; real API, existing SQLite test double, no PostgreSQL DDL.
Run: RUN_BROWSER_TESTS=1 python -m pytest -q tests/test_web_auth_browser.py (pip install playwright; chromium installed).
"""
import os
import socket
import threading
import time
import uvicorn

import pytest
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from pathlib import Path
from test_auth import setup, PASSWORD
from core import audit, auth
from api.routers import auth as auth_router, profile
from api.security import LoginLimiter, allowed_origin, allowed_transport
from fastapi.responses import JSONResponse


@pytest.mark.skipif(os.environ.get("RUN_BROWSER_TESTS") != "1", reason="Opt-in: requires Chromium and local HTTP access")
def test_browser_account_flow(setup):
    pw = pytest.importorskip('playwright.sync_api')
    _, connect, original, _ = setup
    c = connect()
    for i in range(52):
        audit.record(c, 1, 'web.archive.upload', 'archive', target=f'file-{i}.zip')
    audit.record(c, 1, 'web.report.docx', 'report', target='alice-report.docx')
    audit.record(c, 2, 'web.archive.upload', 'archive', target='bob-only.zip')
    c.commit(); c.close()
    app = FastAPI()
    app.state.auth_config = original.state.auth_config
    app.state.auth_connect = connect
    app.state.login_limiter = LoginLimiter()
    @app.middleware('http')
    async def security(request: Request, call_next):
        if request.url.path.startswith('/api/') and not (allowed_origin(request) and allowed_transport(request)):
            return JSONResponse({'detail':'Forbidden'}, status_code=403)
        return await call_next(request)
    app.include_router(auth_router.router, prefix='/api')
    app.include_router(profile.router, prefix='/api')
    app.mount('/', StaticFiles(directory=Path(__file__).resolve().parents[1]/'web', html=True))
    sock = socket.socket(); sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level='error'))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True); thread.start()
    try:
        for _ in range(100):
            if server.started: break
            time.sleep(.05)
        assert server.started
        with pw.sync_playwright() as p:
            executable = os.environ.get('CHROMIUM_PATH')
            browser = p.chromium.launch(executable_path=executable, args=['--no-sandbox'])
            ctx = browser.new_context(); page = ctx.new_page(); errors = []
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.goto(f'http://127.0.0.1:{port}/')
            def login(name, password):
                page.locator('#login-user').fill(name); page.locator('#login-password').fill(password)
                page.get_by_role('button', name='Войти', exact=True).click()
            login('alice', 'wrong'); pw.expect(page.get_by_role('alert')).to_contain_text('Неверный логин или пароль')
            login('alice', PASSWORD); pw.expect(page.locator('.profile-card__name')).to_have_text('Alice')
            pw.expect(page.locator('.profile-stats strong').first).to_have_text('53')
            pw.expect(page.locator('.statuschip')).to_contain_text('Рабочие разделы недоступны')
            assert any(c['name']==auth.COOKIE and c['httpOnly'] for c in ctx.cookies())
            page.reload(); pw.expect(page.locator('.profile-card__name')).to_have_text('Alice')
            page.get_by_role('link', name='Открыть журнал действий').click()
            pw.expect(page.locator('.history-row')).to_have_count(50)
            page.get_by_role('button', name='Далее').click(); pw.expect(page.locator('.history-row')).to_have_count(3)
            page.get_by_role('button', name='Отчёты', exact=True).click(); pw.expect(page.locator('.history-row')).to_have_count(1)
            pw.expect(page.locator('.history-row')).to_contain_text('alice-report.docx')
            page.get_by_role('searchbox').fill('absent'); pw.expect(page.get_by_text('Нет событий', exact=True)).to_be_visible()
            page.get_by_role('button', name='В личный кабинет').click()
            page.get_by_role('button', name='Сменить аккаунт').click(); pw.expect(page.locator('#login-user')).to_be_visible()
            assert not any(c['name']==auth.COOKIE for c in ctx.cookies())
            login('bob', PASSWORD); pw.expect(page.locator('.profile-card__name')).to_have_text('Bob')
            pw.expect(page.locator('.profile-stats strong').first).to_have_text('1')
            page.get_by_role('link', name='Открыть журнал действий').click(); pw.expect(page.locator('.history-row')).to_have_count(1)
            pw.expect(page.locator('.history-row')).to_contain_text('bob-only.zip')
            c=connect(); c.execute('DELETE FROM sessions'); c.commit(); c.close()
            page.get_by_role('button', name='В личный кабинет').click(); pw.expect(page.locator('#login-user')).to_be_visible()
            pw.expect(page.get_by_role('alert')).to_contain_text('Сессия завершена')
            assert not errors, errors
            browser.close()
    finally:
        server.should_exit = True; thread.join(timeout=5)
