"""SQLite/PostgreSQL-хранилище приложения."""
from __future__ import annotations

import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS documents (
    id              INTEGER PRIMARY KEY,
    source_path     TEXT NOT NULL,          -- путь к файлу, из которого читали (может быть конвертированной копией)
    rel_path        TEXT NOT NULL,          -- путь внутри архива, как его видит пользователь
    sha256          TEXT NOT NULL UNIQUE,
    ext             TEXT NOT NULL,
    size_bytes      INTEGER,
    status          TEXT NOT NULL DEFAULT 'new',   -- new | parsed | needs_ocr | unsupported | error
    error           TEXT,
    pages           INTEGER,
    ocr_pages       INTEGER DEFAULT 0,      -- сколько страниц распознано OCR (текст сканов и картинок в PDF)
    -- карточка документа
    title           TEXT,
    doc_type        TEXT,
    doc_date        TEXT,                   -- ISO yyyy-mm-dd, если удалось определить
    revision        TEXT,
    approval        TEXT,                   -- утверждён | проект | не указано
    side            TEXT,                   -- заказчик | подрядчик | не указано
    subsystems      TEXT,                   -- через запятую: EWM, MES, ERP, RMS...
    relevance       INTEGER DEFAULT 0,      -- 0..3 релевантность AMR/RMS
    relevance_score REAL DEFAULT 0,
    family_key      TEXT,                   -- ключ семейства редакций
    is_current      INTEGER DEFAULT 1,      -- 1 — актуальная редакция в своём семействе
    superseded_by   INTEGER REFERENCES documents(id),
    card_source     TEXT DEFAULT 'auto',    -- auto | manual
    created_at      TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS blocks (
    id       INTEGER PRIMARY KEY,
    doc_id   INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    seq      INTEGER NOT NULL,
    page     INTEGER,                       -- номер страницы (pdf) или листа (xlsx); для docx — оценка
    section  TEXT,                          -- ближайший заголовок
    kind     TEXT NOT NULL,                 -- heading | text | table
    text     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_blocks_doc ON blocks(doc_id, seq);

CREATE TABLE IF NOT EXISTS chunks (
    id        INTEGER PRIMARY KEY,
    doc_id    INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    seq       INTEGER NOT NULL,
    page_from INTEGER,
    page_to   INTEGER,
    section   TEXT,
    text      TEXT NOT NULL,
    embedding BLOB                          -- float32-вектор, если считали эмбеддинги
);
CREATE INDEX IF NOT EXISTS ix_chunks_doc ON chunks(doc_id);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text, section, content='chunks', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text, section) VALUES (new.id, new.text, coalesce(new.section, ''));
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text, section) VALUES ('delete', old.id, old.text, coalesce(old.section, ''));
END;

CREATE TABLE IF NOT EXISTS requirements (
    id         INTEGER PRIMARY KEY,
    code       TEXT UNIQUE,                 -- TR-001
    doc_id     INTEGER REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id   INTEGER REFERENCES chunks(id) ON DELETE SET NULL,
    page       INTEGER,
    text       TEXT NOT NULL,
    target     TEXT,                        -- AMR | RMS | AMR+RMS | Другое
    category   TEXT,
    obligation TEXT,
    quote      TEXT,
    quote_score REAL,
    status     TEXT NOT NULL DEFAULT 'auto', -- auto | confirmed | edited | rejected
    comment    TEXT,
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS open_questions (
    id         INTEGER PRIMARY KEY,
    text       TEXT NOT NULL,
    context    TEXT,                        -- откуда возник вопрос: ответ, требование, противоречие
    sources    TEXT,                        -- ссылки на документы через ';'
    status     TEXT NOT NULL DEFAULT 'open', -- open | sent | answered | closed
    answer     TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

-- ===== версия 2: процессы, обмены, ответственность, противоречия =====
CREATE TABLE IF NOT EXISTS processes (
    id            INTEGER PRIMARY KEY,
    code          TEXT UNIQUE,              -- PR-001
    doc_id        INTEGER REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id      INTEGER REFERENCES chunks(id) ON DELETE SET NULL,
    page          INTEGER,
    name          TEXT NOT NULL,
    trigger       TEXT,                     -- что запускает процесс
    initiator     TEXT,                     -- система или роль, которая инициирует перевозку
    amr_role      TEXT,                     -- роботизирован | планируется | обсуждается | вручную
    from_location TEXT,
    to_location   TEXT,
    cargo         TEXT,
    steps         TEXT,                     -- JSON: [{"actor": "...", "action": "..."}]
    quote         TEXT,
    quote_score   REAL,
    status        TEXT NOT NULL DEFAULT 'auto',
    comment       TEXT,
    created_at    TEXT DEFAULT (datetime('now')),
    updated_at    TEXT
);

CREATE TABLE IF NOT EXISTS interfaces (
    id            INTEGER PRIMARY KEY,
    code          TEXT UNIQUE,              -- IF-001
    doc_id        INTEGER REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id      INTEGER REFERENCES chunks(id) ON DELETE SET NULL,
    page          INTEGER,
    source_system TEXT NOT NULL,
    target_system TEXT NOT NULL,
    message       TEXT NOT NULL,            -- что передаётся: транспортное задание, статус, подтверждение...
    protocol      TEXT,                     -- если указан: VDA 5050, REST, IDoc, OPC UA...
    trigger       TEXT,
    quote         TEXT,
    quote_score   REAL,
    status        TEXT NOT NULL DEFAULT 'auto',
    comment       TEXT,
    created_at    TEXT DEFAULT (datetime('now')),
    updated_at    TEXT
);

CREATE TABLE IF NOT EXISTS responsibilities (
    id            INTEGER PRIMARY KEY,
    code          TEXT UNIQUE,              -- RS-001
    doc_id        INTEGER REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id      INTEGER REFERENCES chunks(id) ON DELETE SET NULL,
    page          INTEGER,
    function      TEXT NOT NULL,            -- ключ функции из config/model.yaml
    system        TEXT NOT NULL,
    quote         TEXT,
    quote_score   REAL,
    status        TEXT NOT NULL DEFAULT 'auto',
    comment       TEXT,
    created_at    TEXT DEFAULT (datetime('now')),
    updated_at    TEXT
);

CREATE TABLE IF NOT EXISTS conflicts (
    id          INTEGER PRIMARY KEY,
    key         TEXT NOT NULL UNIQUE,       -- resp:initiate_transport, gap:resp:charging, gap:link:0 ...
    kind        TEXT NOT NULL,              -- contradiction | revision | gap
    title       TEXT NOT NULL,
    details     TEXT,                       -- JSON: варианты с источниками
    signature   TEXT,                       -- набор вариантов; изменился — решение пересматривается
    status      TEXT NOT NULL DEFAULT 'open',  -- open | resolved | dismissed | question
    resolution  TEXT,
    question_id INTEGER REFERENCES open_questions(id) ON DELETE SET NULL,
    updated_at  TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS extraction_log (
    chunk_id INTEGER NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    kind     TEXT NOT NULL,                 -- requirements | processes | interfaces ...
    found    INTEGER,
    error    TEXT,
    done_at  TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (chunk_id, kind)
);

CREATE TABLE IF NOT EXISTS runs (
    id         INTEGER PRIMARY KEY,
    stage      TEXT NOT NULL,
    started_at TEXT DEFAULT (datetime('now')),
    finished_at TEXT,
    info       TEXT
);
"""

POSTGRES_SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id BIGSERIAL PRIMARY KEY,
    source_path TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    sha256 TEXT NOT NULL UNIQUE,
    ext TEXT NOT NULL,
    size_bytes BIGINT,
    status TEXT NOT NULL DEFAULT 'new',
    error TEXT,
    pages INTEGER,
    ocr_pages INTEGER DEFAULT 0,
    title TEXT,
    doc_type TEXT,
    doc_date TEXT,
    revision TEXT,
    approval TEXT,
    side TEXT,
    subsystems TEXT,
    relevance INTEGER DEFAULT 0,
    relevance_score DOUBLE PRECISION DEFAULT 0,
    family_key TEXT,
    is_current INTEGER DEFAULT 1,
    superseded_by BIGINT REFERENCES documents(id),
    card_source TEXT DEFAULT 'auto',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS blocks (
    id BIGSERIAL PRIMARY KEY,
    doc_id BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    page INTEGER,
    section TEXT,
    kind TEXT NOT NULL,
    text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_blocks_doc ON blocks(doc_id, seq);
CREATE TABLE IF NOT EXISTS chunks (
    id BIGSERIAL PRIMARY KEY,
    doc_id BIGINT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    page_from INTEGER,
    page_to INTEGER,
    section TEXT,
    text TEXT NOT NULL,
    embedding BYTEA,
    tsv tsvector GENERATED ALWAYS AS (to_tsvector('russian', coalesce(text, ''))) STORED
);
CREATE INDEX IF NOT EXISTS ix_chunks_doc ON chunks(doc_id);
CREATE INDEX IF NOT EXISTS ix_chunks_tsv ON chunks USING gin(tsv);
CREATE TABLE IF NOT EXISTS requirements (
    id BIGSERIAL PRIMARY KEY,
    code TEXT UNIQUE,
    doc_id BIGINT REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id BIGINT REFERENCES chunks(id) ON DELETE SET NULL,
    page INTEGER,
    text TEXT NOT NULL,
    target TEXT,
    category TEXT,
    obligation TEXT,
    quote TEXT,
    quote_score DOUBLE PRECISION,
    status TEXT NOT NULL DEFAULT 'auto',
    comment TEXT,
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS open_questions (
    id BIGSERIAL PRIMARY KEY,
    text TEXT NOT NULL,
    context TEXT,
    sources TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    answer TEXT,
    created_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS processes (
    id BIGSERIAL PRIMARY KEY,
    code TEXT UNIQUE,
    doc_id BIGINT REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id BIGINT REFERENCES chunks(id) ON DELETE SET NULL,
    page INTEGER,
    name TEXT NOT NULL,
    trigger TEXT,
    initiator TEXT,
    amr_role TEXT,
    from_location TEXT,
    to_location TEXT,
    cargo TEXT,
    steps TEXT,
    quote TEXT,
    quote_score DOUBLE PRECISION,
    status TEXT NOT NULL DEFAULT 'auto',
    comment TEXT,
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS interfaces (
    id BIGSERIAL PRIMARY KEY,
    code TEXT UNIQUE,
    doc_id BIGINT REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id BIGINT REFERENCES chunks(id) ON DELETE SET NULL,
    page INTEGER,
    source_system TEXT NOT NULL,
    target_system TEXT NOT NULL,
    message TEXT NOT NULL,
    protocol TEXT,
    trigger TEXT,
    quote TEXT,
    quote_score DOUBLE PRECISION,
    status TEXT NOT NULL DEFAULT 'auto',
    comment TEXT,
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS responsibilities (
    id BIGSERIAL PRIMARY KEY,
    code TEXT UNIQUE,
    doc_id BIGINT REFERENCES documents(id) ON DELETE CASCADE,
    chunk_id BIGINT REFERENCES chunks(id) ON DELETE SET NULL,
    page INTEGER,
    function TEXT NOT NULL,
    system TEXT NOT NULL,
    quote TEXT,
    quote_score DOUBLE PRECISION,
    status TEXT NOT NULL DEFAULT 'auto',
    comment TEXT,
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS conflicts (
    id BIGSERIAL PRIMARY KEY,
    key TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    details TEXT,
    signature TEXT,
    status TEXT NOT NULL DEFAULT 'open',
    resolution TEXT,
    question_id BIGINT REFERENCES open_questions(id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS extraction_log (
    chunk_id BIGINT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    found INTEGER,
    error TEXT,
    done_at TIMESTAMPTZ DEFAULT now(),
    PRIMARY KEY (chunk_id, kind)
);
CREATE TABLE IF NOT EXISTS runs (
    id BIGSERIAL PRIMARY KEY,
    stage TEXT NOT NULL,
    started_at TIMESTAMPTZ DEFAULT now(),
    finished_at TIMESTAMPTZ,
    info TEXT
);
"""

def _postgres_sql(sql: str) -> str:
    """Переводит SQLite placeholders и время к синтаксису PostgreSQL."""
    out = []
    i = 0
    quote = None
    while i < len(sql):
        char = sql[i]
        if quote:
            out.append("%%" if char == "%" else char)
            if char == quote:
                if i + 1 < len(sql) and sql[i + 1] == quote:
                    out.append(sql[i + 1])
                    i += 1
                else:
                    quote = None
        elif char in ("'", '"'):
            quote = char
            out.append(char)
        elif char == "?":
            out.append("%s")
        elif char == "%":
            out.append("%%")
        elif char == ":" and i + 1 < len(sql) and sql[i + 1] == ":":
            out.append("::")
            i += 1
        elif char == ":" and i + 1 < len(sql) and (sql[i + 1].isalpha() or sql[i + 1] == "_"):
            end = i + 2
            while end < len(sql) and (sql[end].isalnum() or sql[end] == "_"):
                end += 1
            out.append(f"%({sql[i + 1:end]})s")
            i = end - 1
        else:
            out.append(char)
        i += 1
    return re.sub(r"datetime\(\s*'now'\s*\)", "CURRENT_TIMESTAMP", "".join(out), flags=re.IGNORECASE)


_POOLS: dict[str, Any] = {}
_POOLS_LOCK = threading.Lock()


class _PostgresConnection:
    """Обёртка над соединением PostgreSQL. close() возвращает соединение в пул."""

    dialect = "postgresql"

    def __init__(self, connection, pool=None):
        self._connection = connection
        self._pool = pool
        self._closed = False

    def execute(self, sql, params=()):
        return self._connection.execute(_postgres_sql(sql), params)

    def executemany(self, sql, seq_of_params):
        return self._connection.cursor().executemany(_postgres_sql(sql), seq_of_params)

    def commit(self):
        return self._connection.commit()

    def rollback(self):
        return self._connection.rollback()

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._pool is not None:
            try:
                self._connection.rollback()
            except Exception:
                pass
            try:
                self._connection.execute("RESET statement_timeout")
                self._connection.commit()
            except Exception:
                try:
                    self._connection.rollback()
                except Exception:
                    pass
            self._pool.putconn(self._connection)
        else:
            self._connection.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None:
            try:
                self.rollback()
            except Exception:
                pass
        self.close()
        return False

    def __getattr__(self, name):
        return getattr(self._connection, name)


def connect(db_file: Path | str):
    db_value = str(db_file)
    if db_value.lower().startswith(("postgresql://", "postgres://")):
        return _connect_postgres(db_value)
    db_file = Path(db_value)
    if str(db_file) != ":memory:":
        db_file.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_file), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if str(db_file) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    _migrate(conn)
    return conn


def _missing_postgres_app_schema(conn) -> list[str]:
    required = {
        "documents": {
            "id", "source_path", "rel_path", "sha256", "ext", "ocr_pages",
            "title", "doc_type", "doc_date", "revision", "approval", "side",
            "subsystems", "relevance", "relevance_score", "family_key",
            "is_current", "superseded_by", "card_source",
        },
        "blocks": {"id", "doc_id", "seq", "kind", "text"},
        "chunks": {"id", "doc_id", "seq", "text", "embedding", "tsv"},
        "requirements": {"id", "code", "text", "status"},
        "open_questions": {"id", "text", "status"},
        "processes": {"id", "code", "name", "status"},
        "interfaces": {"id", "code", "source_system", "target_system", "message", "status"},
        "responsibilities": {"id", "code", "function", "system", "status"},
        "conflicts": {"id", "key", "kind", "title", "status"},
        "extraction_log": {"chunk_id", "kind", "found", "done_at"},
        "runs": {"id", "stage"},
    }
    available = conn.execute(
        """SELECT table_name, column_name, is_nullable
           FROM information_schema.columns
           WHERE table_schema = current_schema()"""
    ).fetchall()
    columns = {}
    nullability = {}
    for row in available:
        columns.setdefault(row["table_name"], set()).add(row["column_name"])
        nullability[(row["table_name"], row["column_name"])] = row["is_nullable"]

    missing = []
    for table, required_columns in required.items():
        if table not in columns:
            missing.append(f"{table} (таблица отсутствует)")
            continue
        absent = sorted(required_columns - columns[table])
        if absent:
            missing.append(f"{table}.{', '.join(absent)}")
    if nullability.get(("chunks", "document_id")) == "NO":
        missing.append("chunks.document_id (должен допускать NULL)")
    if nullability.get(("extraction_log", "fact_kind")) == "NO":
        missing.append("extraction_log.fact_kind (должен допускать NULL)")
    return missing


def _ensure_postgres_schema(conn) -> None:
    """Проверка/создание прикладной схемы. Вызывается один раз при создании пула."""
    table = conn.execute(
        "SELECT to_regclass('public.documents') IS NOT NULL AS exists"
    ).fetchone()
    if not table or not table["exists"]:
        for statement in POSTGRES_SCHEMA.split(";"):
            if statement.strip():
                conn.execute(statement)
        conn.commit()
        return
    missing = _missing_postgres_app_schema(conn)
    if missing:
        raise RuntimeError(
            "Схема PostgreSQL не соответствует приложению DocAnalyzer. "
            "Запустите scripts/prepare_postgres_for_app.sql от владельца базы "
            "перед запуском приложения. Отсутствуют: "
            + ", ".join(missing)
        )


def _get_pool(database_url: str):
    """Синглтон ConnectionPool на URL. Схема проверяется один раз при создании."""
    with _POOLS_LOCK:
        pool = _POOLS.get(database_url)
        if pool is not None:
            return pool

        try:
            from psycopg.rows import dict_row
            from psycopg_pool import ConnectionPool
        except ImportError as exc:
            raise RuntimeError(
                "Для PostgreSQL установите зависимости проекта: pip install -r requirements.txt"
            ) from exc

        kwargs = {
            "conninfo": database_url,
            "min_size": 1,
            "max_size": 10,
            "max_idle": 300.0,
            "kwargs": {
                "row_factory": dict_row,
                "options": "-c statement_timeout=30000 -c idle_in_transaction_session_timeout=300000",
            },
            "check": ConnectionPool.check_connection,
        }
        pool = ConnectionPool(**kwargs)
        pool.open(wait=True)

        raw = pool.getconn()
        try:
            _ensure_postgres_schema(raw)
        except Exception:
            pool.putconn(raw)
            pool.close()
            raise
        else:
            pool.putconn(raw)

        _POOLS[database_url] = pool
        return pool


def _connect_postgres(database_url: str):
    pool = _get_pool(database_url)
    raw = pool.getconn()
    return _PostgresConnection(raw, pool=pool)


def close_all_pools() -> None:
    """Закрыть все пулы (для lifespan FastAPI при остановке процесса)."""
    with _POOLS_LOCK:
        pools = list(_POOLS.values())
        _POOLS.clear()
    for pool in pools:
        try:
            pool.close()
        except Exception:
            pass


def _migrate(conn: sqlite3.Connection) -> None:
    """Доводит базу, созданную прежними версиями, до текущей схемы."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(documents)")}
    if "ocr_pages" not in cols:
        conn.execute("ALTER TABLE documents ADD COLUMN ocr_pages INTEGER DEFAULT 0")
        conn.commit()


def rows(conn: sqlite3.Connection, sql: str, params: tuple | dict = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def one(conn: sqlite3.Connection, sql: str, params: tuple | dict = ()) -> dict | None:
    r = conn.execute(sql, params).fetchone()
    return dict(r) if r else None


def update(conn: sqlite3.Connection, table: str, row_id: int, **fields) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(f"UPDATE {table} SET {cols} WHERE id = ?", (*fields.values(), row_id))
    conn.commit()