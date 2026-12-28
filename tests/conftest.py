import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import rag  # noqa: E402
from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402

DOCS = [
    {
        "id": "2401.00001",
        "title": "Sparse Attention for Long Context Retrieval",
        "abstract": "We present a sparse attention mechanism for retrieval over long documents. Sparse attention reduces memory use while keeping retrieval accuracy high in language models.",
        "authors": "A. One, B. Two",
        "categories": ["cs.CL"],
        "doi": "",
        "journal_ref": "",
        "comments": "",
    },
    {
        "id": "2401.00002",
        "title": "Vector Databases for Retrieval Augmented Generation",
        "abstract": "Retrieval augmented generation combines a language model with an external document index. We compare vector databases on recall and latency for retrieval augmented generation.",
        "authors": "C. Three, D. Four",
        "categories": ["cs.IR"],
        "doi": "10.1000/test",
        "journal_ref": "",
        "comments": "",
    },
    {
        "id": "2401.00003",
        "title": "Protein Folding with Graph Neural Networks",
        "abstract": "Graph neural networks predict protein folding structure from amino acid sequences. Our method improves protein folding benchmarks compared with sequence baselines.",
        "authors": "E. Five",
        "categories": ["q-bio.BM"],
        "doi": "",
        "journal_ref": "",
        "comments": "",
    },
]


@pytest.fixture
def settings(tmp_path):
    dataset = tmp_path / "docs.jsonl"
    dataset.write_text("\n".join(json.dumps(d) for d in DOCS), encoding="utf-8")
    return Settings(
        jwt_secret="test-secret-test-secret-test-secret-32",
        db_path=str(tmp_path / "test.db"),
        dataset_path=str(dataset),
        rate_limit_per_minute=100,
        demo_password="kaji-demo",
    )


@pytest.fixture
def client(settings):
    app = create_app(settings)
    with TestClient(app) as test_client:
        yield test_client


def login(client: TestClient, username: str = "analyst", password: str = "kaji-demo") -> str:
    response = client.post("/api/auth/token", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def auth(client: TestClient, username: str = "analyst") -> dict:
    return {"Authorization": f"Bearer {login(client, username)}"}


def make_client(**overrides):
    base = dict(
        jwt_secret="test-secret-test-secret-test-secret-32",
        db_path=str(Path(overrides["dataset_path"]).parent / "test.db"),
        dataset_path=str(Path(overrides["dataset_path"])),
        rate_limit_per_minute=100,
        demo_password="kaji-demo",
    )
    base.update(overrides)
    return create_app(Settings(**base))
