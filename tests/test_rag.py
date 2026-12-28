import json

from app import rag
from tests.conftest import DOCS


def _write(tmp_path, docs):
    path = tmp_path / "docs.jsonl"
    path.write_text("\n".join(json.dumps(d) for d in docs), encoding="utf-8")
    return str(path)


def test_ingest_and_search_ranks_relevant_document_first(tmp_path):
    db = str(tmp_path / "kaji.db")
    dataset = _write(tmp_path, DOCS)
    assert rag.ingest_jsonl(db, dataset) == 3
    assert rag.doc_count(db) == 3

    results = rag.search(db, "protein folding graph neural networks", k=3)
    assert results[0]["id"] == "2401.00003"
    assert results[0]["categories"] == ["q-bio.BM"]
    assert results[0]["score"] > 0


def test_ingest_splits_space_separated_categories(tmp_path):
    db = str(tmp_path / "kaji.db")
    doc = dict(DOCS[0], categories=["cs.IR cs.CL"])
    rag.ingest_jsonl(db, _write(tmp_path, [doc]))
    assert rag.search(db, "sparse attention retrieval", k=1)[0]["categories"] == ["cs.IR", "cs.CL"]


def test_ingest_is_idempotent(tmp_path):
    db = str(tmp_path / "kaji.db")
    dataset = _write(tmp_path, DOCS)
    rag.ingest_jsonl(db, dataset)
    rag.ingest_jsonl(db, dataset)
    assert rag.doc_count(db) == 3


def test_search_with_only_stopwords_returns_empty_even_when_doc_has_them(tmp_path):
    db = str(tmp_path / "kaji.db")
    doc = dict(DOCS[0], abstract="This is in the paper on it and to be or an as by we do.")
    rag.ingest_jsonl(db, _write(tmp_path, [doc]))
    assert rag.search(db, "what is the", k=3) == []
    assert rag.search(db, "it is in to be or an", k=3) == []


def test_title_match_outranks_abstract_match(tmp_path):
    db = str(tmp_path / "kaji.db")
    docs = [
        dict(DOCS[0], id="1", title="Quantum Error Correction Survey", abstract="Codes protect logical qubits from noise in large devices."),
        dict(DOCS[1], id="2", title="Device Survey", abstract="Quantum error correction codes protect logical qubits from noise."),
    ]
    rag.ingest_jsonl(db, _write(tmp_path, docs))
    results = rag.search(db, "quantum error correction", k=2)
    assert results[0]["id"] == "1"


def test_search_does_not_break_on_quotes(tmp_path):
    db = str(tmp_path / "kaji.db")
    rag.ingest_jsonl(db, _write(tmp_path, DOCS))
    results = rag.search(db, 'sparse "attention" retrieval', k=2)
    assert results and results[0]["id"] == "2401.00001"


def test_search_prefers_document_with_all_terms(tmp_path):
    db = str(tmp_path / "kaji.db")
    rag.ingest_jsonl(db, _write(tmp_path, DOCS))
    results = rag.search(db, "protein folding retrieval", k=3)
    assert [r["id"] for r in results] == ["2401.00003"]


def test_search_drops_single_term_noise(tmp_path):
    db = str(tmp_path / "kaji.db")
    rag.ingest_jsonl(db, _write(tmp_path, DOCS))
    assert rag.search(db, "protein illumination", k=3) == []


def test_search_returns_empty_when_no_term_matches(tmp_path):
    db = str(tmp_path / "kaji.db")
    rag.ingest_jsonl(db, _write(tmp_path, DOCS))
    assert rag.search(db, "medieval poetry illumination", k=3) == []
