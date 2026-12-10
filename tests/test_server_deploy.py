"""Server policy tests; SQLite is a test double, not PostgreSQL acceptance."""
from pathlib import Path
import yaml
import pytest
from fastapi.testclient import TestClient
from api.app import create_app
from core.config import load_settings
from test_auth import setup, sign_in, PASSWORD


def test_server_template(tmp_path, monkeypatch):
    monkeypatch.delenv('DOCANALYZER_DATABASE_URL', raising=False)
    template = yaml.safe_load(Path('deploy/settings.server.yaml').read_text())
    assert template['auth']['mode'] == 'required'
    assert template['auth']['legacy_operator_login'] == ''
    assert template['database']['url'] == ''
    with pytest.raises(RuntimeError):
        create_app(load_settings(template))
    template['auth']['mode'] = 'legacy_local'
    template['paths'] = dict(data_dir=str(tmp_path), output_dir=str(tmp_path/'out'), db_file=str(tmp_path/'db.sqlite'))
    app = create_app(load_settings(template))
    with TestClient(app) as c:
        assert c.get('/api/health').status_code == 200
        assert c.get('/').status_code == 200
        for path in ('/api/docs', '/api/openapi.json', '/redoc'):
            assert c.get(path).status_code == 404
        assert app.state.core.llm is None
        assert app.state.core.llm_or_none() is None
        assert c.get('/api/status').json()['state'] == 'disabled'
        for path in ('/archive/process','/archive/upload','/archive/embeddings','/extraction/run','/report/docx','/report/xlsx','/report/diagrams'):
            assert c.post('/api'+path, json={}).status_code == 403
        assert not (tmp_path/'uploads').exists()
        assert app.state.core.jobs.current() is None


def test_server_auth_gate(setup):
    c, _, app, _ = setup
    from dataclasses import replace
    app.state.auth_config = replace(app.state.auth_config, legacy_operator_login='')
    assert c.get('/api/documents').status_code == 401
    assert sign_in(c).status_code == 200
    assert c.get('/api/auth/me').status_code == 200
    assert c.get('/api/documents').status_code == 403
    assert 'Secure' in c.post('/api/auth/login', json={'login':'alice','password':PASSWORD}).headers['set-cookie']


def test_pilot_user_commands(setup, monkeypatch):
    import sys
    from core import auth
    from scripts import pilot_users
    c, connect, _, _ = setup
    # SQLite fixture cannot execute FOR UPDATE. Strip only that PostgreSQL syntax
    # for the double; real row locking must be verified against PostgreSQL.
    class Adapter:
        def __init__(self):
            self.conn = connect()
        def execute(self, sql, params=()):
            return self.conn.execute(sql.replace(' FOR UPDATE', ''), params)
        def __getattr__(self, name):
            return getattr(self.conn, name)
    monkeypatch.setattr(auth, 'connect_existing', lambda _: Adapter())
    monkeypatch.setattr(pilot_users, 'password', lambda: PASSWORD)
    def run(*args):
        monkeypatch.setattr(sys, 'argv', ['pilot_users.py', *args])
        assert pilot_users.main() == 0
    run('create', '--login','pilot_test','--full-name','Pilot Test','--project-id','10','--role','viewer')
    assert sign_in(c, 'pilot_test').status_code == 200
    assert c.get('/api/auth/me').json()['projects'][0]['role']['code'] == 'viewer'
    run('grant','--login','pilot_test','--project-id','10','--role','analyst')
    assert c.get('/api/auth/me').json()['projects'][0]['role']['code'] == 'analyst'
    monkeypatch.setattr(pilot_users,'password',lambda: 'new-test-password-123')
    run('password','--login','pilot_test')
    assert c.get('/api/auth/me').status_code == 401
    assert sign_in(c,'pilot_test','new-test-password-123').status_code == 200
    run('disable','--login','pilot_test')
    assert c.get('/api/auth/me').status_code == 401
    assert sign_in(c,'pilot_test','new-test-password-123').status_code == 401
