"""Управление пилотными учётками через существующий core.auth; без DDL."""
from __future__ import annotations
import argparse
import getpass
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def password():
    if not sys.stdin.isatty():
        raise ValueError('Требуется интерактивный терминал')
    p = getpass.getpass('Новый пароль: ')
    if not 12 <= len(p) <= 1024 or p != getpass.getpass('Повторите пароль: '):
        raise ValueError('Пароли не совпадают или длина вне 12–1024 символов')
    return p


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    for name in ('create', 'grant', 'password', 'disable'):
        p = sub.add_parser(name)
        p.add_argument('--login', required=True)
        if name == 'create':
            p.add_argument('--full-name', required=True)
            p.add_argument('--email')
        if name in ('create', 'grant'):
            p.add_argument('--project-id', required=True, type=int)
            p.add_argument('--role', required=True)
    a = parser.parse_args()
    from core.auth import connect_existing, hash_password
    from core.config import load_settings
    from core.db import one
    conn = None
    try:
        if not a.login.strip() or len(a.login) > 255:
            raise ValueError('Некорректный логин')
        if a.action in ('create', 'grant') and a.project_id <= 0:
            raise ValueError('ID проекта должен быть положительным')
        secret = password() if a.action in ('create', 'password') else None
        conn = connect_existing(load_settings())
        if a.action in ('create', 'grant'):
            project = one(conn, 'SELECT id FROM projects WHERE id = ? AND archived_at IS NULL', (a.project_id,))
            role = one(conn, 'SELECT id FROM roles WHERE code = ?', (a.role,))
            if not project or not role:
                raise ValueError('Активный проект или роль не найдены')
        if a.action == 'create':
            if not a.full_name.strip():
                raise ValueError('Укажите имя')
            user = one(conn, 'INSERT INTO users (login, full_name, email, password_hash) VALUES (?, ?, ?, ?) RETURNING id', (a.login, a.full_name, a.email, hash_password(secret)))
        else:
            user = one(conn, 'SELECT id FROM users WHERE login = ? FOR UPDATE', (a.login,))
            if not user:
                raise ValueError('Пользователь не найден')
        uid = user['id']
        if a.action in ('create', 'grant'):
            # Не предполагаем наличие конкретного UNIQUE constraint для ON CONFLICT.
            conn.execute('DELETE FROM project_members WHERE project_id = ? AND user_id = ?', (a.project_id, uid))
            conn.execute('INSERT INTO project_members (project_id, user_id, role_id) VALUES (?, ?, ?)', (a.project_id, uid, role['id']))
        elif a.action == 'password':
            conn.execute('UPDATE users SET password_hash = ? WHERE id = ?', (hash_password(secret), uid))
            conn.execute('DELETE FROM sessions WHERE user_id = ?', (uid,))
        elif a.action == 'disable':
            conn.execute('UPDATE users SET is_active = FALSE WHERE id = ?', (uid,))
            conn.execute('DELETE FROM sessions WHERE user_id = ?', (uid,))
        conn.commit()
        print(f'Готово: {a.action}, user_id={uid}')
    except Exception as e:
        if conn is not None:
            conn.rollback()
        print(f'Ошибка: {e if isinstance(e, ValueError) else type(e).__name__}', file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
