from time import perf_counter
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from . import guardrails, rag
from .models import ModelGateway


class AgentState(TypedDict, total=False):
    question: str
    top_k: int
    subqueries: list[str]
    plan: list[str]
    route: str
    sources: list[dict]
    answer: str
    citations: list[dict]
    grounding: dict
    no_evidence: bool
    steps: list[dict]


def _add_step(state: AgentState, stage: str, detail: str, started: float) -> list[dict]:
    steps = list(state.get("steps", []))
    steps.append({"stage": stage, "detail": detail, "ms": int((perf_counter() - started) * 1000)})
    return steps


def build_graph(gateway: ModelGateway, db_path: str):
    def planner(state: AgentState) -> dict:
        t0 = perf_counter()
        queries, route = gateway.plan(state["question"])
        return {
            "subqueries": queries,
            "plan": [f"Search: {q}" for q in queries],
            "route": route,
            "steps": _add_step(state, "plan", f"{len(queries)} search queries via {route}", t0),
        }

    def researcher(state: AgentState) -> dict:
        t0 = perf_counter()
        best: dict[str, dict] = {}
        hits = 0
        for subquery in state["subqueries"]:
            for doc in rag.search(db_path, subquery, k=state["top_k"]):
                hits += 1
                if doc["id"] not in best or doc["score"] > best[doc["id"]]["score"]:
                    best[doc["id"]] = doc
        sources = sorted(best.values(), key=lambda d: -d["score"])[: state["top_k"]]
        detail = f"{len(sources)} abstracts kept from {hits} hits across {len(state['subqueries'])} queries"
        return {"sources": sources, "steps": _add_step(state, "research", detail, t0)}

    def answerer(state: AgentState) -> dict:
        t0 = perf_counter()
        sources = state.get("sources", [])
        if not sources:
            return {
                "answer": "No abstracts matched this question. Try more specific terms, or ask an admin to ingest a larger sample.",
                "citations": [],
                "no_evidence": True,
                "route": gateway.route_for("answer", 1),
                "steps": _add_step(state, "answer", "no evidence retrieved", t0),
            }
        text, route = gateway.answer(state["question"], sources, len(state["subqueries"]))
        citations = [
            {
                "ref": i + 1,
                "id": src["id"],
                "title": src["title"],
                "authors": src["authors"],
                "categories": src["categories"],
                "doi": src["doi"],
                "score": src["score"],
                "url": f"https://arxiv.org/abs/{src['id']}",
            }
            for i, src in enumerate(sources)
        ]
        return {
            "answer": text,
            "citations": citations,
            "route": route,
            "no_evidence": False,
            "steps": _add_step(state, "answer", f"{len(citations)} citations, model tier {route}", t0),
        }

    def validator(state: AgentState) -> dict:
        t0 = perf_counter()
        result = guardrails.check_output(
            state.get("answer", ""), state.get("sources", []), state.get("no_evidence", False)
        )
        detail = f"grounded={result['grounded']}, ratio={result['grounding_ratio']}"
        if result["flags"]:
            detail += ", flags=" + ",".join(result["flags"])
        return {
            "answer": result["answer"],
            "grounding": {k: result[k] for k in ("grounded", "grounding_ratio", "masked", "flags")},
            "steps": _add_step(state, "validate", detail, t0),
        }

    graph = StateGraph(AgentState)
    graph.add_node("planner", planner)
    graph.add_node("researcher", researcher)
    graph.add_node("answerer", answerer)
    graph.add_node("validator", validator)
    graph.add_edge(START, "planner")
    graph.add_edge("planner", "researcher")
    graph.add_edge("researcher", "answerer")
    graph.add_edge("answerer", "validator")
    graph.add_edge("validator", END)
    return graph.compile()
