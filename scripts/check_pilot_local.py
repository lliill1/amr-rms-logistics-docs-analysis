"""Non-destructive HTTP smoke check for an already running local pilot stand.
Uses existing accounts and prompts for passwords; no credentials in CLI or output.
"""
from __future__ import annotations

import argparse
import getpass
from contextlib import ExitStack

import requests


class CheckError(RuntimeError):
    pass


def check(session, base, method, path, expected, **kwargs):
    try:
        response = session.request(method, base + path, timeout=30, allow_redirects=False, **kwargs)
    except requests.RequestException as exc:
        raise CheckError(f'{method} {path}: {type(exc).__name__}') from None
    if response.status_code != expected:
        raise CheckError(f'{method} {path}: {response.status_code}, ожидалось {expected}')
    print(f'OK {expected} {method} {path}')
    return response


def session_for(stack):
    session = stack.enter_context(requests.Session())
    session.trust_env = False  # local test; do not send credentials through a configured proxy
    return session


def sign_in(session, base, login):
    print(f'Проверка учётки {login}')
    password = getpass.getpass('Пароль: ')
    check(session, base, 'POST', '/api/auth/login', 200, json={'login': login, 'password': password})
    del password
    result = check(session, base, 'GET', '/api/auth/me', 200).json()
    if result.get('login') != login:
        raise CheckError('Не совпал логин текущей сессии')
    return result


def check_member(session, base, login, role, project_id, require_hits):
    profile = sign_in(session, base, login)
    if not any(p['id'] == project_id and p['role']['code'] == role and
               'pilot.workspace.full' in p['permissions'] and p['archived_at'] is None
               for p in profile['projects']):
        raise CheckError(f'{login}: нет ожидаемого разрешения в активном пилотном проекте')
    for path in ('/api/meta', '/api/status', '/api/archive/summary', '/api/documents'):
        response = check(session, base, 'GET', path, 200)
        if path == '/api/documents' and require_hits and not response.json()['total']:
            raise CheckError('Архив пуст; сначала обработайте демо-архив')
    for mode in ('rms', 'general'):
        result = check(session, base, 'POST', '/api/ask', 200,
                       json={'question': 'транспортное задание', 'profile': mode}).json()
        if result.get('profile') != mode:
            raise CheckError(f'Ответ не соответствует режиму {mode}')
        if require_hits and not result.get('hits'):
            raise CheckError(f'Нет поисковых фрагментов в режиме {mode}')
        print(f'  {mode}: {len(result.get("hits", []))} фрагментов')


def logout(session, base):
    check(session, base, 'POST', '/api/auth/logout', 204)
    check(session, base, 'GET', '/api/meta', 401)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-id', type=int, required=True)
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--admin-login', default='pilot_admin')
    parser.add_argument('--analyst-login', default='pilot_analyst')
    parser.add_argument('--no-member-login', default='pilot_no_member')
    parser.add_argument('--require-hits', action='store_true', help='Require nonempty demo archive and search hits')
    args = parser.parse_args()
    if args.project_id <= 0 or not 1 <= args.port <= 65535:
        parser.error('Invalid project ID or port')
    if len({args.admin_login, args.analyst_login, args.no_member_login}) != 3:
        parser.error('Specify three distinct existing accounts')
    base = f'http://127.0.0.1:{args.port}'
    with ExitStack() as stack:
        anonymous, admin, analyst, denied = [session_for(stack) for _ in range(4)]
        try:
            check(anonymous, base, 'GET', '/api/health', 200)
            check(anonymous, base, 'GET', '/', 200)
            check(anonymous, base, 'GET', '/api/documents', 401)
            for path in ('/api/docs', '/api/openapi.json'):
                check(anonymous, base, 'GET', path, 404)
            check_member(admin, base, args.admin_login, 'pilot_admin', args.project_id, args.require_hits)
            check_member(analyst, base, args.analyst_login, 'pilot_analyst', args.project_id, args.require_hits)
            logout(admin, base)
            check(analyst, base, 'GET', '/api/meta', 200)
            logout(analyst, base)
            profile = sign_in(denied, base, args.no_member_login)
            if profile['projects']:
                raise CheckError('Контрольный пользователь должен быть без членства в проектах')
            for path in ('/api/meta', '/api/status', '/api/documents'):
                check(denied, base, 'GET', path, 403)
            check(denied, base, 'POST', '/api/ask', 403, json={'question': 'AMR'})
            logout(denied, base)
        except (CheckError, ValueError, KeyError) as exc:
            print(f'FAIL: {exc}')
            return 1
        finally:
            # Revoke any sessions left after a failed check; do not print cookies or responses.
            for s in (admin, analyst, denied):
                if s.cookies:
                    try:
                        s.post(base + '/api/auth/logout', timeout=5, allow_redirects=False)
                    except requests.RequestException:
                        pass
    print('HTTP smoke check passed. RMS/general navigation and login form: verify in browser.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
