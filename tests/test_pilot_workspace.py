"""HTTP regression on a SQLite auth double + real local SQLite archive.
PostgreSQL and the seed SQL need a separate real-database rehearsal.
"""
from dataclasses import replace
import time

import pytest
from fastapi.testclient import TestClient

from api.state import AppState
from core.config import load_settings
from scripts.create_user import create_user
from scripts.make_demo_archive import make
from test_auth import setup, PASSWORD


@pytest.fixture
def pilot(setup):
    client, connect, app, tmp_path = setup
    c = connect()
    c.executescript("""
        INSERT INTO roles (id,code,description) VALUES
            (10,'pilot_admin','Pilot admin'),(11,'pilot_analyst','Pilot analyst');
        INSERT INTO permissions (id,code) VALUES (10,'pilot.workspace.full');
        INSERT INTO role_permissions VALUES (10,10),(11,10);
        UPDATE project_members SET role_id=10 WHERE user_id=1 AND project_id=10;
        UPDATE project_members SET role_id=11 WHERE user_id=2 AND project_id=10;
    """)
    create_user(c, login='no_member', full_name='No Member', email=None, password=PASSWORD)
    create_user(c, login='other_project', full_name='Other Project', email=None, password=PASSWORD,
                project_id=20, role_code='pilot_admin')
    create_user(c, login='no_permission', full_name='No Permission', email=None, password=PASSWORD,
                project_id=10, role_code='viewer')
    c.commit()
    c.close()
    app.state.auth_config = replace(app.state.auth_config, legacy_operator_login='')
    # Auth remains required via the existing fixture. Archive/search uses actual
    # application state and data instead of a mocked HTTP response.
    settings = load_settings({
        'database': {'url': ''},
        'auth': {'mode': 'legacy_local', 'pilot_project_id': 10, 'legacy_operator_login': ''},
        'paths': {'data_dir': str(tmp_path / 'data'), 'output_dir': str(tmp_path / 'out'),
                  'db_file': str(tmp_path / 'data' / 'app.sqlite')},
        'llm': {'enabled': False}, 'search': {'use_vectors': False},
        'ocr': {'enabled': False}, 'server': {'heavy_jobs': True},
    })
    app.state.core = AppState(settings)
    return client, connect, app, tmp_path


def login(client, name):
    r = client.post('/api/auth/login', json={'login': name, 'password': PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()


def test_two_pilot_users_share_archive_and_fts(pilot):
    client, _, app, tmp = pilot
    assert client.get('/api/health').status_code == 200
    assert client.get('/').status_code == 200
    for path in ('/api/meta', '/api/status', '/api/documents'):
        assert client.get(path).status_code == 401
    assert client.post('/api/ask', json={'question': 'AMR'}).status_code == 401
    assert login(client, 'alice')['login'] == 'alice'
    archive = make(tmp / 'demo')
    r = client.post('/api/archive/process', json={'path': str(archive)})
    assert r.status_code == 202, r.text
    job_id = r.json()['id']
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        job = client.get(f'/api/jobs/{job_id}').json()
        if job['state'] != 'running':
            break
        time.sleep(.05)
    assert job['state'] == 'done', job
    assert client.get('/api/archive/summary').json()['chunks'] > 0
    # Separate sessions; both accounts must see the actual same demo archive.
    with TestClient(app, base_url='https://testserver') as second:
        assert login(second, 'bob')['login'] == 'bob'
        for c in (client, second):
            assert c.get('/api/meta').status_code == 200
            assert c.get('/api/status').json()['state'] == 'disabled'
            assert c.get('/api/documents').json()['total'] > 0
            for profile in ('rms', 'general'):
                res = c.post('/api/ask', json={'question': 'транспортное задание', 'profile': profile})
                assert res.status_code == 200, res.text
                assert res.json()['profile'] == profile
                assert res.json()['hits']
        app.state.core.settings.raw['server']['heavy_jobs'] = False
        assert second.post('/api/archive/process', json={'path': str(archive)}).status_code == 403
        assert second.post('/api/auth/logout').status_code == 204
        assert second.get('/api/documents').status_code == 401
        assert client.get('/api/documents').status_code == 200
    assert client.post('/api/auth/logout').status_code == 204
    assert client.get('/api/meta').status_code == 401


@pytest.mark.parametrize('name', ['no_member', 'other_project', 'no_permission'])
def test_deny_without_matching_membership_and_permission(pilot, name):
    client, _, _, _ = pilot
    login(client, name)
    assert client.get('/api/auth/me').status_code == 200
    for path in ('/api/meta', '/api/status', '/api/documents', '/api/archive/summary', '/api/jobs/current'):
        assert client.get(path).status_code == 403
    assert client.post('/api/ask', json={'question': 'AMR'}).status_code == 403
    assert client.post('/api/archive/process', json={'path': 'not-important'}).status_code == 403


def test_pilot_access_revoked_and_archived(pilot):
    client, connect, _, _ = pilot
    login(client, 'alice')
    assert client.get('/api/meta').status_code == 200
    c = connect()
    c.execute('DELETE FROM role_permissions WHERE role_id=10 AND permission_id=10')
    c.commit()
    assert client.get('/api/meta').status_code == 403
    c.execute('INSERT INTO role_permissions VALUES (10,10)')
    c.commit()
    assert client.get('/api/meta').status_code == 200
    c.execute('UPDATE projects SET archived_at=CURRENT_TIMESTAMP WHERE id=10')
    c.commit()
    c.close()
    assert client.get('/api/meta').status_code == 403


@pytest.mark.parametrize('project_id', [None, 0, -1, True, '10', 999])
def test_invalid_or_unconfigured_pilot_fails_closed(pilot, project_id):
    client, _, app, _ = pilot
    app.state.core.settings.raw['auth']['pilot_project_id'] = project_id
    login(client, 'alice')
    assert client.get('/api/meta').status_code == 403
    # The explicitly configured original legacy path still works.
    app.state.auth_config = replace(app.state.auth_config, legacy_operator_login='alice')
    assert client.get('/api/meta').status_code == 200
