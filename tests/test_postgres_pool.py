"""Тесты пула соединений PostgreSQL (core.db)."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest


def test_sqlite_memory_does_not_create_pool():
    from core import db

    before = dict(db._POOLS)
    conn = db.connect(":memory:")
    try:
        assert conn is not None
        conn.execute("SELECT 1")
        assert db._POOLS == before
    finally:
        conn.close()


def test_sqlite_temp_file_still_works(tmp_path):
    from core import db

    path = tmp_path / "t.db"
    before = dict(db._POOLS)
    conn = db.connect(path)
    try:
        row = conn.execute("SELECT 1 AS n").fetchone()
        assert row[0] == 1 or row["n"] == 1
        assert db._POOLS == before
    finally:
        conn.close()


def test_postgres_pool_reuses_same_pool_object():
    from core import db

    url = "postgresql://user:pass@localhost:5432/testdb_pool_unit"
    fake_raw = MagicMock(name="raw_conn")
    fake_pool = MagicMock(name="pool")
    fake_pool.getconn.return_value = fake_raw
    created = []

    def fake_get_pool(database_url: str):
        assert database_url == url
        if not created:
            created.append(fake_pool)
            with db._POOLS_LOCK:
                db._POOLS[database_url] = fake_pool
        return db._POOLS[database_url]

    with patch.object(db, "_get_pool", side_effect=fake_get_pool):
        c1 = db.connect(url)
        c1.close()
        c2 = db.connect(url)
        c2.close()

    assert c1._pool is fake_pool
    assert c2._pool is fake_pool
    assert fake_pool.getconn.call_count == 2
    assert fake_pool.putconn.call_count == 2

    with db._POOLS_LOCK:
        db._POOLS.pop(url, None)


def test_postgres_connection_close_returns_to_pool():
    from core.db import _PostgresConnection

    raw = MagicMock()
    pool = MagicMock()
    conn = _PostgresConnection(raw, pool=pool)
    conn.close()
    pool.putconn.assert_called_once_with(raw)
    raw.rollback.assert_called()
    raw.execute.assert_called_once_with("RESET statement_timeout")
    raw.commit.assert_called_once()
    conn.close()
    assert pool.putconn.call_count == 1


def test_postgres_connection_without_pool_closes_raw():
    from core.db import _PostgresConnection

    raw = MagicMock()
    conn = _PostgresConnection(raw, pool=None)
    conn.close()
    raw.close.assert_called_once()


def test_invalid_url_raises_on_first_connect():
    from core import db

    url = "postgresql://invalid:5432/no_such_db_for_pool_test"
    with patch.object(db, "_get_pool", side_effect=RuntimeError("bad url")):
        with pytest.raises(RuntimeError, match="bad url"):
            db.connect(url)


def test_close_all_pools_clears_cache():
    from core import db

    fake = MagicMock()
    with db._POOLS_LOCK:
        db._POOLS["postgresql://x"] = fake
    db.close_all_pools()
    fake.close.assert_called_once()
    assert db._POOLS == {}


def test_auth_connect_existing_uses_db_connect():
    from core import auth

    class S:
        database_url = "postgresql://u:p@localhost/db"

    with patch("core.db.connect") as mock_connect:
        mock_connect.return_value = MagicMock()
        conn = auth.connect_existing(S())
        mock_connect.assert_called_once_with(S.database_url)
        assert conn is mock_connect.return_value