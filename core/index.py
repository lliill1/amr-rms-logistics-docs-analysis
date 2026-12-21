"""Фрагменты для поиска и гибридный поиск: полнотекстовый (SQLite FTS5) + векторный (эмбеддинги), слияние RRF."""
from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass

import numpy as np

from .llm import LLMError
from . import glossary
from .db import rows

logger = logging.getLogger(__name__)

STOPWORDS = set("""и в во не что он на я с со как а то все она так его но да ты к у же вы за бы по только ее мне было вот от
меня еще нет о из ему теперь когда даже ну вдруг ли если уже или ни быть был него до вас нибудь опять уж вам ведь там потом
себя ничего ей может они тут где есть надо ней для мы тебя их чем была сам чтоб без будто чего раз тоже себе под будет ж тогда
кто этот того потому этого какой совсем ним здесь этом один почти мой тем чтобы нее сейчас были куда зачем всех никогда можно
при наконец два об другой хоть после над больше тот через эти нас про всего них какая много разве три эту моя впрочем хорошо
свою этой перед иногда лучше чуть том нельзя такой им более всегда конечно всю между какие какое каких который которая которые
должен должна должно должны the a an of to in for and or is are""".split())


@dataclass
class Hit:
    chunk_id: int
    doc_id: int
    text: str
    section: str | None
    page_from: int | None
    page_to: int | None
    rel_path: str
    title: str | None
    is_current: int
    approval: str | None
    side: str | None
    score: float


# ---------- нарезка ----------

def make_chunks(blocks: list[dict], max_chars: int = 2500, overlap: int = 200) -> list[dict]:
    """Склеивает блоки одного раздела в фрагменты до max_chars. Заголовок начинает новый фрагмент;
    слишком длинные блоки (большие таблицы) режутся по строкам."""
    chunks: list[dict] = []
    cur: list[str] = []
    cur_section = None
    page_from = page_to = None

    def emit():
        text = "\n".join(cur).strip()
        if text:
            chunks.append({"text": text, "section": cur_section, "page_from": page_from, "page_to": page_to})

    for b in blocks:
        page = b.get("page")
        # новый раздел — новый фрагмент, без перекрытия
        if b["kind"] == "heading" or b.get("section") != cur_section:
            emit()
            cur, cur_section, page_from, page_to = [], b.get("section"), page, page
        pieces = _split_long(b["text"], max_chars) if len(b["text"]) > max_chars else [b["text"]]
        for piece in pieces:
            if cur and sum(len(x) + 1 for x in cur) + len(piece) > max_chars:
                emit()
                prev = "\n".join(cur)
                tail = prev[-overlap:] if overlap else ""
                cur, page_from = ([tail] if tail else []), page_to
            cur.append(piece)
            page_to = page
            if page_from is None:
                page_from = page
    emit()
    return chunks


def _split_long(text: str, max_chars: int) -> list[str]:
    lines = text.split("\n")
    header = lines[0] if " | " in lines[0] else None  # таблица: повторяем шапку
    out, buf, size = [], [], 0
    for line in lines:
        if size + len(line) > max_chars and buf:
            out.append("\n".join(buf))
            buf, size = ([header] if header else []), len(header or "")
        if len(line) > max_chars:  # очень длинная строка без переносов
            for i in range(0, len(line), max_chars):
                out.append(line[i:i + max_chars])
            continue
        buf.append(line)
        size += len(line) + 1
    if buf:
        out.append("\n".join(buf))
    return out


def index_document(conn: sqlite3.Connection, doc_id: int, max_chars: int, overlap: int) -> int:
    conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
    blocks = rows(conn, "SELECT kind, text, page, section FROM blocks WHERE doc_id = ? ORDER BY seq", (doc_id,))
    chunks = make_chunks(blocks, max_chars, overlap)
    conn.executemany(
        "INSERT INTO chunks(doc_id, seq, page_from, page_to, section, text) VALUES (?, ?, ?, ?, ?, ?)",
        [(doc_id, i, c["page_from"], c["page_to"], c["section"], c["text"]) for i, c in enumerate(chunks)],
    )
    conn.commit()
    return len(chunks)


def embed_missing(conn: sqlite3.Connection, llm, batch: int = 32, progress=None, max_chars: int = 6000) -> int:
    """Считает векторы по батчам, пропуская только ошибочные или слишком длинные части."""
    todo = rows(conn, """SELECT c.id, c.text, c.section, d.title FROM chunks c JOIN documents d ON d.id = c.doc_id
                         WHERE c.embedding IS NULL ORDER BY c.id""")
    if max_chars < 1:
        raise ValueError("llm.embed_max_chars должен быть положительным числом")
    done = processed = skipped = 0

    def embed_part(part: list[dict]) -> None:
        nonlocal done, processed, skipped
        texts = [_embed_text(row, max_chars) for row in part]
        try:
            vectors = llm.embed(texts)
            if len(vectors) != len(part):
                raise LLMError("Модель вернула неверное количество векторов")
        except LLMError as exc:
            if exc.status_code == 413 and len(part) > 1:
                middle = len(part) // 2
                embed_part(part[:middle])
                embed_part(part[middle:])
                return
            skipped += len(part)
            processed += len(part)
            logger.warning(
                "Эмбеддинги пропущены для %d фрагм. (ошибка Ollama, HTTP %s)",
                len(part), exc.status_code or "без статуса",
            )
            if progress:
                progress(processed, len(todo))
            return

        conn.executemany(
            "UPDATE chunks SET embedding = ? WHERE id = ?",
            [(vector.astype(np.float32).tobytes(), row["id"]) for vector, row in zip(vectors, part)],
        )
        conn.commit()
        done += len(part)
        processed += len(part)
        if progress:
            progress(processed, len(todo))

    for i in range(0, len(todo), batch):
        embed_part(todo[i:i + batch])
    if skipped:
        logger.warning("Эмбеддинги: готово %d из %d, пропущено %d", done, len(todo), skipped)
    return done


def _embed_text(r: dict, max_chars: int = 6000) -> str:
    head = " / ".join(x for x in (r.get("title"), r.get("section")) if x)
    return (head + "\n" + r["text"])[:max_chars]


# ---------- поиск ----------

def _fts_terms(query: str) -> list[str]:
    words = re.findall(r"[\wёЁ\-/]+", query.lower())
    terms = []
    for w in words:
        w = w.strip("-/")
        if len(w) < 2 or w in STOPWORDS:
            continue
        if re.search(r"[а-яё]", w) and len(w) > 5:
            w = w[: max(4, len(w) - 2)]  # грубый стемминг: отрезаем окончание
        w = re.sub(r"[^\wё]", " ", w).strip()
        for part in w.split():
            terms.append(f'"{part}"*')
    return list(dict.fromkeys(terms))


def fts_search(conn: sqlite3.Connection, query: str, limit: int = 30, only_current: bool = True) -> list[tuple[int, float]]:
    terms = _fts_terms(query + " " + " ".join(glossary.expand_query(query)))
    if not terms:
        return []
    cond = "AND d.is_current = 1" if only_current else ""
    if getattr(conn, "dialect", None) == "postgresql":
        match = " | ".join(term.strip('"*') for term in terms)
        sql = f"""SELECT c.id, ts_rank_cd(c.tsv, to_tsquery('russian', ?)) AS s
                  FROM chunks c JOIN documents d ON d.id = c.doc_id
                  WHERE c.tsv @@ to_tsquery('russian', ?) {cond}
                  ORDER BY s DESC LIMIT ?"""
        return [(r["id"], float(r["s"])) for r in conn.execute(sql, (match, match, limit)).fetchall()]
    match = " OR ".join(terms)
    sql = f"""SELECT c.id, bm25(chunks_fts) AS s FROM chunks_fts
              JOIN chunks c ON c.id = chunks_fts.rowid JOIN documents d ON d.id = c.doc_id
              WHERE chunks_fts MATCH ? {cond} ORDER BY s LIMIT ?"""
    return [(r[0], -r[1]) for r in conn.execute(sql, (match, limit)).fetchall()]


def vector_search(conn: sqlite3.Connection, query_vec: np.ndarray, limit: int = 30,
                  only_current: bool = True) -> list[tuple[int, float]]:
    cond = "AND d.is_current = 1" if only_current else ""
    data = conn.execute(f"""SELECT c.id, c.embedding FROM chunks c JOIN documents d ON d.id = c.doc_id
                            WHERE c.embedding IS NOT NULL {cond}""").fetchall()
    if not data:
        return []
    if getattr(conn, "dialect", None) == "postgresql":
        ids = np.array([r["id"] for r in data])
        embeddings = [r["embedding"] for r in data]
    else:
        ids = np.array([r[0] for r in data])
        embeddings = [r[1] for r in data]
    mat = np.vstack([np.frombuffer(value, dtype=np.float32) for value in embeddings])
    q = query_vec.reshape(-1).astype(np.float32)
    if mat.shape[1] != q.shape[0]:
        return []
    sims = mat @ q
    top = np.argsort(-sims)[:limit]
    return [(int(ids[i]), float(sims[i])) for i in top]


def rrf(*ranked: list[tuple[int, float]], k: int = 60) -> list[tuple[int, float]]:
    scores: dict[int, float] = {}
    for lst in ranked:
        for rank, (cid, _s) in enumerate(lst):
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank + 1)
    return sorted(scores.items(), key=lambda x: -x[1])


def search(conn: sqlite3.Connection, query: str, llm=None, top_k: int = 6, only_current: bool = True,
           use_vectors: bool = True, max_per_doc: int = 2) -> list[Hit]:
    """Гибридный поиск. max_per_doc — сколько фрагментов одного документа попадает в выдачу (0 — без ограничения),
    чтобы один большой документ не вытеснял остальные источники."""
    lists = [fts_search(conn, query, only_current=only_current)]
    if use_vectors and llm is not None:
        try:
            qv = llm.embed([query])
            if qv.size:
                lists.append(vector_search(conn, qv[0], only_current=only_current))
        except Exception:  # noqa: BLE001 — без эмбеддингов работаем только на полнотексте
            pass
    merged = rrf(*lists)
    if not merged:
        return []
    ids = [cid for cid, _ in merged]
    meta = {r["id"]: r for r in rows(conn, f"""
        SELECT c.id, c.doc_id, c.text, c.section, c.page_from, c.page_to,
               d.rel_path, d.title, d.is_current, d.approval, d.side
        FROM chunks c JOIN documents d ON d.id = c.doc_id WHERE c.id IN ({",".join("?" * len(ids))})""", ids)}
    picked: list[tuple[int, float]] = []
    per_doc: dict[int, int] = {}
    overflow: list[tuple[int, float]] = []
    for cid, sc in merged:
        if cid not in meta:
            continue
        d = meta[cid]["doc_id"]
        if max_per_doc and per_doc.get(d, 0) >= max_per_doc:
            overflow.append((cid, sc))
            continue
        per_doc[d] = per_doc.get(d, 0) + 1
        picked.append((cid, sc))
        if len(picked) >= top_k:
            break
    if len(picked) < top_k:              # других документов не нашлось — добираем из тех же
        picked += overflow[: top_k - len(picked)]
    return [Hit(chunk_id=cid, score=sc, **{k: v for k, v in meta[cid].items() if k != "id"}) for cid, sc in picked]
