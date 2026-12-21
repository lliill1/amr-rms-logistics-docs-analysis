"""Opt-in Chromium smoke test using the real UI/API and SQLite test database.
RUN_BROWSER_TESTS=1 CHROMIUM_PATH=/usr/bin/chromium python -m pytest -q tests/test_pilot_browser.py
"""
import os
import socket
import threading
import time

import pytest
import uvicorn

from core.pipeline import run_all
from scripts.make_demo_archive import make
from test_auth import setup, PASSWORD
from test_pilot_workspace import pilot


@pytest.mark.skipif(os.environ.get('RUN_BROWSER_TESTS') != '1', reason='Opt-in: requires Chromium and local HTTP')
def test_pilot_browser_modes_and_logout(pilot):
    pw = pytest.importorskip('playwright.sync_api')
    _, _, app, tmp = pilot
    state = app.state.core
    conn = state.connect()
    try:
        stats = run_all(conn, state.settings, make(tmp / 'browser-demo'), llm=None)
        assert stats.chunks > 0
    finally:
        conn.close()

    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, log_level='error'))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(.05)
        assert server.started
        with pw.sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH'), args=['--no-sandbox'])
            errors = []
            base = f'http://127.0.0.1:{port}'
            def sign_in_ui(context, login):
                page = context.new_page()
                page.on('pageerror', lambda error: errors.append(str(error)))
                page.goto(base)
                page.locator('#login-user').fill(login)
                page.locator('#login-password').fill(PASSWORD)
                page.get_by_role('button', name='Войти', exact=True).click()
                pw.expect(page.locator('.profile-card__name')).to_be_visible()
                return page
            admin_ctx = browser.new_context()
            analyst_ctx = browser.new_context()
            admin = sign_in_ui(admin_ctx, 'alice')
            analyst = sign_in_ui(analyst_ctx, 'bob')
            rms_links = ('Факты и ревью', 'Логистика и системы', 'Отчёт')
            for page in (admin, analyst):
                page.get_by_role('link', name='Архив и обработка', exact=True).click()
                pw.expect(page.get_by_role('heading', name='Архив и обработка', exact=True)).to_be_visible()
                page.get_by_role('link', name='Вопросы к архиву', exact=True).click()
                pw.expect(page.get_by_role('heading', name='Вопросы к архиву', exact=True)).to_be_visible()
                for name in rms_links:
                    pw.expect(page.get_by_role('link', name=name, exact=True)).to_be_visible()
                page.get_by_label('Режим аналитики').select_option('general')
                for name in rms_links:
                    pw.expect(page.get_by_role('link', name=name, exact=True)).to_have_count(0)
                page.get_by_label('Вопрос к архиву').fill('транспортное задание')
                with page.expect_response(lambda r: r.url.endswith('/api/ask') and r.request.method == 'POST') as pending:
                    page.get_by_role('button', name='Спросить', exact=True).click()
                response = pending.value
                assert response.status == 200 and response.json()['profile'] == 'general'
                assert response.json()['hits']
                pw.expect(page.locator('.src').first).to_be_visible()
                page.get_by_label('Режим аналитики').select_option('rms')
                for name in rms_links:
                    pw.expect(page.get_by_role('link', name=name, exact=True)).to_be_visible()
            admin.get_by_role('button', name='Открыть личный кабинет').click()
            admin.get_by_role('button', name='Выйти', exact=True).click()
            pw.expect(admin.locator('#login-user')).to_be_visible()
            assert analyst_ctx.request.get(base + '/api/meta').status == 200
            no_member_ctx = browser.new_context()
            denied = sign_in_ui(no_member_ctx, 'no_member')
            denied.get_by_role('link', name='Архив и обработка', exact=True).click()
            pw.expect(denied.get_by_text('Рабочий раздел недоступен', exact=True)).to_be_visible()
            pw.expect(denied.get_by_text('Нет доступа к рабочим разделам.', exact=True)).to_be_visible()
            assert not errors, errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=5)
