import json
import re
import sqlite3
import threading
from pathlib import Path

from .guardrails import SHORT_TERMS, STOPWORDS

TERM_RE = re.compile(r"[a-z0-9]{2,}")
BM25_WEIGHTS = "0.0, 8.0, 1.0, 2.0, 1.0"
_INGEST_LOCK = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    abstract TEXT NOT NULL,
    authors TEXT NOT NULL,
    categories TEXT NOT NULL,
    doi TEXT NOT NULL,
    journal_ref TEXT NOT NULL,
    comments TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(
    id UNINDEXED, title, abstract, authors, categories,
    tokenize='unicode61 remove_diacritics 2'
);
"""


def _connect(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path, timeout=5)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=5000")
    if db_path != ":memory:":
        con.execute("PRAGMA journal_mode=WAL")
    return con


def init_db(db_path: str) -> None:
    with _connect(db_path) as con:
        con.executescript(SCHEMA)


def extract_terms(text: str, limit: int = 12) -> list[str]:
    seen: list[str] = []
    for term in TERM_RE.findall(text.lower()):
        if term in STOPWORDS or (len(term) < 3 and term not in SHORT_TERMS) or term in seen:
            continue
        seen.append(term)
        if len(seen) >= limit:
            break
    return seen


def ingest_jsonl(db_path: str, jsonl_path: str) -> int:
    rows = []
    with open(jsonl_path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            doc = json.loads(line)
            categories = [c for item in doc.get("categories", []) for c in item.split()]
            rows.append(
                (
                    doc["id"],
                    doc["title"],
                    doc["abstract"],
                    doc.get("authors", ""),
                    ", ".join(categories),
                    doc.get("doi", ""),
                    doc.get("journal_ref", ""),
                    doc.get("comments", ""),
                )
            )
    init_db(db_path)
    with _INGEST_LOCK, _connect(db_path) as con:
        con.execute("DELETE FROM docs")
        con.execute("DELETE FROM docs_fts")
        con.executemany(
            "INSERT INTO docs (id, title, abstract, authors, categories, doi, journal_ref, comments)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        con.executemany(
            "INSERT INTO docs_fts (id, title, abstract, authors, categories) VALUES (?, ?, ?, ?, ?)",
            [(r[0], r[1], r[2], r[3], r[4]) for r in rows],
        )
    return len(rows)


def doc_count(db_path: str) -> int:
    if not Path(db_path).exists():
        return 0
    with _connect(db_path) as con:
        try:
            return con.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        except sqlite3.OperationalError:
            return 0


def search(db_path: str, query: str, k: int = 5) -> list[dict]:
    terms = extract_terms(query)
    if not terms:
        return []
    sql = f"""
        SELECT d.id, d.title, d.abstract, d.authors, d.categories, d.doi,
               -bm25(docs_fts, {BM25_WEIGHTS}) AS relevance
        FROM docs_fts JOIN docs d ON d.id = docs_fts.id
        WHERE docs_fts MATCH ?
        ORDER BY bm25(docs_fts, {BM25_WEIGHTS})
        LIMIT ?
    """
    quoted = ['"' + t.replace('"', "") + '"' for t in terms]
    with _connect(db_path) as con:
        # All terms first for precision; otherwise accept partial matches that hit at least two terms.
        rows = con.execute(sql, (" AND ".join(quoted), k)).fetchall()
        if not rows:
            needed = min(2, len(terms))
            candidates = con.execute(sql, (" OR ".join(quoted), min(k * 4, 50))).fetchall()
            rows = [
                row
                for row in candidates
                if len(set(terms) & set(TERM_RE.findall((row["title"] + " " + row["abstract"]).lower()))) >= needed
            ][:k]
    return [
        {
            "id": row["id"],
            "title": row["title"],
            "abstract": row["abstract"],
            "authors": row["authors"],
            "categories": [c.strip() for c in row["categories"].split(",") if c.strip()],
            "doi": row["doi"],
            "score": round(float(row["relevance"]), 3),
        }
        for row in rows
    ]
