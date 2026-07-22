import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, List

DB_DIR = Path(__file__).resolve().parent.parent / "data"
DB_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DB_DIR / "knowledge.db"
CHUNK_SIZE = 1_000
CHUNK_OVERLAP = 180

SQL_CREATE_DOCUMENTS = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    text TEXT NOT NULL,
    ingested_at TEXT NOT NULL
);
"""

DOCUMENT_COLUMNS = {
    "summary": "TEXT NOT NULL DEFAULT ''",
    "topics": "TEXT NOT NULL DEFAULT ''",
    "quality_score": "REAL NOT NULL DEFAULT 0",
}


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_connection() as conn:
        conn.execute(SQL_CREATE_DOCUMENTS)
        existing_columns = {row["name"] for row in conn.execute("PRAGMA table_info(documents)")}
        for name, definition in DOCUMENT_COLUMNS.items():
            if name not in existing_columns:
                conn.execute(f"ALTER TABLE documents ADD COLUMN {name} {definition}")
        conn.execute(
            "UPDATE documents SET quality_score = CASE WHEN source LIKE 'https://%' THEN 55 ELSE 45 END WHERE quality_score = 0"
        )
        conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS document_chunks USING fts5(document_id UNINDEXED, text, title, source)")
        # Existing installations predate FTS; index their saved documents once.
        missing = conn.execute(
            """SELECT d.id, d.title, d.source, d.text FROM documents d
               WHERE NOT EXISTS (SELECT 1 FROM document_chunks c WHERE c.document_id = d.id)"""
        ).fetchall()
        for doc in missing:
            conn.executemany(
                "INSERT INTO document_chunks (document_id, text, title, source) VALUES (?, ?, ?, ?)",
                [(doc["id"], chunk, doc["title"], doc["source"]) for chunk in chunk_text(doc["text"])],
            )


def chunk_text(text: str) -> Iterable[str]:
    text = re.sub(r"\s+", " ", text).strip()
    start = 0
    while start < len(text):
        end = min(len(text), start + CHUNK_SIZE)
        if end < len(text):
            boundary = text.rfind(" ", start, end)
            if boundary > start + CHUNK_SIZE // 2:
                end = boundary
        yield text[start:end].strip()
        if end >= len(text):
            break
        start = max(end - CHUNK_OVERLAP, start + 1)


def save_document(source: str, title: str, text: str, summary: str = "", topics: str = "", quality_score: float = 0) -> int:
    init_db()
    now = datetime.now(timezone.utc).isoformat()
    chunks = list(chunk_text(text))
    with get_connection() as conn:
        existing = conn.execute("SELECT id FROM documents WHERE source = ?", (source,)).fetchone()
        if existing:
            doc_id = existing["id"]
            conn.execute(
                "UPDATE documents SET title = ?, text = ?, summary = ?, topics = ?, quality_score = ?, ingested_at = ? WHERE id = ?",
                (title, text, summary, topics, quality_score, now, doc_id),
            )
            conn.execute("DELETE FROM document_chunks WHERE document_id = ?", (doc_id,))
        else:
            cursor = conn.execute(
                "INSERT INTO documents (source, title, text, summary, topics, quality_score, ingested_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (source, title, text, summary, topics, quality_score, now),
            )
            doc_id = cursor.lastrowid
        conn.executemany(
            "INSERT INTO document_chunks (document_id, text, title, source) VALUES (?, ?, ?, ?)",
            [(doc_id, chunk, title, source) for chunk in chunks],
        )
        return doc_id


def get_documents() -> List[dict]:
    init_db()
    with get_connection() as conn:
        rows = conn.execute("SELECT id, source, title, text, summary, topics, quality_score, ingested_at FROM documents ORDER BY ingested_at DESC").fetchall()
    return [dict(row) for row in rows]


def get_document_summaries() -> List[dict]:
    init_db()
    with get_connection() as conn:
        rows = conn.execute(
            "SELECT id, source, title, summary, topics, quality_score, ingested_at, length(text) AS character_count FROM documents ORDER BY ingested_at DESC"
        ).fetchall()
    return [dict(row) for row in rows]


def _fts_query(topic: str) -> str:
    terms = re.findall(r"[\w]{2,}", topic.lower())[:12]
    return " OR ".join(f'"{term}"' for term in terms)


def search_documents(topic: str, limit: int = 6) -> List[dict]:
    init_db()
    query = _fts_query(topic)
    if not query:
        return []
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT d.id, d.source, d.title, d.summary, d.topics, d.quality_score, c.text, d.ingested_at, bm25(document_chunks) AS score
               FROM document_chunks c JOIN documents d ON d.id = c.document_id
               WHERE document_chunks MATCH ?
               ORDER BY score LIMIT ?""",
            (query, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def delete_document(doc_id: int) -> bool:
    init_db()
    with get_connection() as conn:
        conn.execute("DELETE FROM document_chunks WHERE document_id = ?", (doc_id,))
        return conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,)).rowcount > 0


def clear_documents() -> None:
    init_db()
    with get_connection() as conn:
        conn.execute("DELETE FROM document_chunks")
        conn.execute("DELETE FROM documents")
