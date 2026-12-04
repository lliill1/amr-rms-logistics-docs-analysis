"""Создание учётной записи в существующей PostgreSQL; без DDL и создания ролей/проектов."""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.auth import connect_existing, hash_password
from core.config import load_settings
from core.db import one


def create_user(conn, *, login, full_name, email, password, project_id=None, role_code=None):
    if not login.strip() or len(login) > 255 or not full_name.strip():
        raise ValueError("Логин и имя обязательны; логин до 255 символов")
    if not 12 <= len(password) <= 1024:
        raise ValueError("Пароль должен содержать от 12 до 1024 символов")
    if (project_id is None) != (role_code is None):
        raise ValueError("Проект и роль указываются вместе")
    role = None
    if project_id is not None:
        if not one(conn, "SELECT id FROM projects WHERE id = ?", (project_id,)):
            raise ValueError("Проект не найден")
        role = one(conn, "SELECT id FROM roles WHERE code = ?", (role_code,))
        if not role:
            raise ValueError("Роль не найдена")
    user = one(conn, "INSERT INTO users (login, full_name, email, password_hash) VALUES (?, ?, ?, ?) RETURNING id",
               (login, full_name, email, hash_password(password)))
    if role:
        conn.execute("INSERT INTO project_members (project_id, user_id, role_id) VALUES (?, ?, ?)",
                     (project_id, user["id"], role["id"]))
    return user["id"]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--login", required=True)
    ap.add_argument("--full-name", required=True)
    ap.add_argument("--email")
    ap.add_argument("--project-id", type=int)
    ap.add_argument("--role")
    args = ap.parse_args()
    if (args.project_id is None) != (args.role is None):
        ap.error("--project-id и --role указываются вместе")
    if args.project_id is not None and args.project_id <= 0:
        ap.error("--project-id должен быть положительным")
    if not sys.stdin.isatty():
        ap.error("Запустите скрипт в интерактивном терминале для безопасного ввода пароля")
    password = getpass.getpass("Пароль: ")
    if password != getpass.getpass("Повторите пароль: "):
        ap.error("Пароли не совпадают")
    conn = None
    try:
        conn = connect_existing(load_settings())
        user_id = create_user(conn, login=args.login, full_name=args.full_name, email=args.email,
                              password=password, project_id=args.project_id, role_code=args.role)
        conn.commit()
    except ValueError as exc:
        ap.exit(1, f"Ошибка: {exc}\n")
    except Exception as exc:
        message = "Логин или email уже существует" if getattr(exc, "sqlstate", None) == "23505" else type(exc).__name__
        ap.exit(1, f"Не удалось создать пользователя: {message}\n")
    finally:
        if conn is not None:
            conn.close()
    print(f"Пользователь создан, id={user_id}")


if __name__ == "__main__":
    main()
