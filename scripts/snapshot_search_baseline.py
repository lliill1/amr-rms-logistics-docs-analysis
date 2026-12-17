"""Снимок эталона поиска фрагментов для режима RMS (без вызова LLM).

Использование:
    python scripts/snapshot_search_baseline.py
    python scripts/snapshot_search_baseline.py --questions tests/data/control_questions.txt \\
        --out tests/data/control_questions_baseline_rms.json

Поиск совпадает с core.ask.ask до вызова модели:
only_current=True, top_k и max_per_document из settings, use_vectors=False
(эталон не зависит от Ollama и эмбеддингов).

Для регрессии после переключателя режимов: в режиме rms набор chunk_ids
по каждому вопросу должен совпасть с этим файлом (на той же базе/архиве).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import db
from core.config import load_settings
from core.index import search


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--questions",
        type=Path,
        default=ROOT / "tests/data/control_questions.txt",
        help="Текстовый файл: один вопрос на строку",
    )
    ap.add_argument(
        "--out",
        type=Path,
        default=ROOT / "tests/data/control_questions_baseline_rms.json",
        help="Куда записать JSON-эталон",
    )
    ap.add_argument(
        "--top-k",
        type=int,
        default=None,
        help="Переопределить search.top_k из settings",
    )
    args = ap.parse_args()

    settings = load_settings()
    questions = [
        line.strip()
        for line in args.questions.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not questions:
        raise SystemExit(f"Нет вопросов в {args.questions}")

    conn = db.connect(settings.database_target)
    top_k = args.top_k if args.top_k is not None else int(settings.get("search.top_k", 6))
    max_per_doc = int(settings.get("search.max_per_document", 2))

    out: list[dict] = []
    for q in questions:
        hits = search(
            conn,
            q,
            llm=None,
            top_k=top_k,
            only_current=True,
            use_vectors=False,
            max_per_doc=max_per_doc,
        )
        out.append(
            {
                "question": q,
                "chunk_ids": [h.chunk_id for h in hits],
                "sources": [
                    {
                        "chunk_id": h.chunk_id,
                        "rel_path": h.rel_path,
                        "page_from": h.page_from,
                        "page_to": h.page_to,
                        "is_current": bool(h.is_current),
                    }
                    for h in hits
                ],
            }
        )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    empty = sum(1 for row in out if not row["chunk_ids"])
    print(f"Saved {len(out)} questions -> {args.out} (empty hits: {empty})")
    if empty:
        print("WARNING: есть вопросы без фрагментов — лучше переформулировать или проверить индекс.")


if __name__ == "__main__":
    main()
