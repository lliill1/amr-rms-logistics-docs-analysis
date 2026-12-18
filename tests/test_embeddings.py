import numpy as np

from core import db, index
from core.llm import LLMError, OllamaClient


def test_ollama_embedding_input_is_capped():
    client = OllamaClient(embed_max_chars=12)
    calls = []

    def post(path, payload):
        calls.append((path, payload))
        return {"embeddings": [[1.0, 0.0]]}

    client._post = post

    result = client.embed(["x" * 50])

    assert calls == [("/api/embed", {"model": "bge-m3", "input": ["x" * 12]})]
    np.testing.assert_array_equal(result, [[1.0, 0.0]])


def test_embed_missing_splits_413_and_skips_only_oversized_chunk(caplog):
    conn = db.connect(":memory:")
    doc_id = conn.execute(
        """INSERT INTO documents (source_path, rel_path, sha256, ext, title, status)
           VALUES (?, ?, ?, ?, ?, ?) RETURNING id""",
        ("source.txt", "source.txt", "test-sha", "txt", "Test", "parsed"),
    ).fetchone()["id"]
    conn.executemany(
        "INSERT INTO chunks (doc_id, seq, text) VALUES (?, ?, ?)",
        [(doc_id, 0, "short"), (doc_id, 1, "x" * 100), (doc_id, 2, "also short")],
    )
    conn.commit()

    class LengthLimitedLLM:
        def embed(self, texts):
            if len(texts) > 1 or any(len(text) > 40 for text in texts):
                raise LLMError("context length exceeded", status_code=413)
            return np.ones((len(texts), 2), dtype=np.float32)

    try:
        assert index.embed_missing(conn, LengthLimitedLLM(), batch=3) == 2
        embeddings = conn.execute("SELECT embedding FROM chunks ORDER BY seq").fetchall()
        assert [row["embedding"] is not None for row in embeddings] == [True, False, True]
        assert "пропущено 1" in caplog.text
    finally:
        conn.close()
