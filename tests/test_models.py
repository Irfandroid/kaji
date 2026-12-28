import pytest

from app.config import Settings
from app.models import ModelGateway, ModelUnavailable, local_answer, local_plan

SOURCES = [
    {
        "title": "Sparse Attention for Long Context Retrieval",
        "abstract": "We present a sparse attention mechanism for retrieval over long documents. Sparse attention reduces memory use while keeping retrieval accuracy high.",
        "authors": "A. One",
        "categories": ["cs.CL"],
        "doi": "",
        "score": 3.2,
    }
]


def test_local_plan_splits_comparison():
    assert local_plan("compare sparse attention and vector databases") == ["sparse attention", "vector databases"]
    assert local_plan("How does protein folding work?") == ["How does protein folding work"]
    assert local_plan("sparse attention vs. dense attention") == ["sparse attention", "dense attention"]
    assert local_plan("x and y") == ["x and y"]


def test_local_answer_cites_each_source():
    answer = local_answer("sparse attention retrieval", SOURCES)
    assert "[1]" in answer
    assert "sparse attention" in answer.lower()


def test_gateway_mode_and_routing():
    local = ModelGateway(Settings(llm_base_url="", llm_api_key=""))
    assert local.mode == "local"
    assert local.route_for("answer", 3) == "local"

    llm = ModelGateway(Settings(llm_base_url="https://example.test/v1", llm_api_key="k"))
    assert llm.mode == "llm"
    assert llm.route_for("plan", 1) == "fast"
    assert llm.route_for("answer", 1) == "fast"
    assert llm.route_for("answer", 2) == "strong"


def test_dead_llm_endpoint_raises_model_unavailable():
    gateway = ModelGateway(
        Settings(llm_base_url="http://127.0.0.1:9/v1", llm_api_key="k", llm_timeout_seconds=0.5)
    )
    with pytest.raises(ModelUnavailable):
        gateway.answer("sparse attention", SOURCES, 1)
