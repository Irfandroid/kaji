import re

import httpx

from .config import Settings
from .rag import extract_terms

SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


class ModelUnavailable(RuntimeError):
    pass


def _clean_line(line: str) -> str:
    line = re.sub(r"^(?:[-*\u2022]|\d+[.)])\s*", "", line.strip())
    return line.strip().strip("\"'")


def local_plan(question: str) -> list[str]:
    q = question.strip().rstrip("?").strip()
    parts = [q]
    lowered = q.lower()
    for sep in (";", " vs. ", " vs ", " versus ", " compare ", " between ", " and "):
        if sep not in lowered:
            continue
        pieces = [p.strip(" ,?") for p in re.split(re.escape(sep), q, flags=re.I)]
        pieces = [p for p in pieces if len(p) >= 4]
        if len(pieces) < 2:
            continue
        if sep == " and " and any(len(p.split()) < 2 for p in pieces):
            continue
        parts = pieces[:3]
        break
    cleaned = []
    for part in parts:
        part = re.sub(r"^(?:compare|contrast|difference between)\s+", "", part, flags=re.I).strip()
        if part:
            cleaned.append(part[:200])
    return cleaned or [q[:200]]


def local_answer(question: str, sources: list[dict]) -> str:
    terms = set(extract_terms(question))
    lines = []
    for i, src in enumerate(sources, 1):
        text = f"{src['title']}. {src['abstract']}"
        sentences = [s.strip() for s in SENTENCE_SPLIT.split(text) if len(s.strip()) > 40]
        best = max(sentences, key=lambda s: len(terms & set(extract_terms(s))), default=text[:280])
        lines.append(f"- {best[:280]} [{i}]")
    return "\n".join(lines)


class ModelGateway:
    """Routes each task to a tier: local extractive, fast model, or strong model."""

    def __init__(self, settings: Settings):
        self.settings = settings

    @property
    def mode(self) -> str:
        return "llm" if (self.settings.llm_base_url and self.settings.llm_api_key) else "local"

    def route_for(self, task: str, complexity: int) -> str:
        if self.mode == "local":
            return "local"
        if task == "answer" and complexity > 1:
            return "strong"
        return "fast"

    def plan(self, question: str) -> tuple[list[str], str]:
        route = self.route_for("plan", 1)
        if route == "local":
            return local_plan(question), route
        raw = self._chat(
            self.settings.llm_model_fast,
            [
                {
                    "role": "system",
                    "content": "You turn a research question into at most 3 short literature search queries over arXiv abstracts. Reply with one query per line, no numbering, no commentary.",
                },
                {"role": "user", "content": question},
            ],
            max_tokens=120,
        )
        queries = [q[:120] for q in (_clean_line(line) for line in raw.splitlines()) if q][:3]
        if not queries:
            raise ModelUnavailable("planner returned no queries")
        return queries, route

    def answer(self, question: str, sources: list[dict], complexity: int) -> tuple[str, str]:
        route = self.route_for("answer", complexity)
        if route == "local":
            return local_answer(question, sources), route
        model = self.settings.llm_model_fast if route == "fast" else self.settings.llm_model_strong
        blocks = [
            f"[{i}] Title: {src['title']}\nAuthors: {src['authors']}\nAbstract: {src['abstract']}"
            for i, src in enumerate(sources, 1)
        ]
        raw = self._chat(
            model,
            [
                {
                    "role": "system",
                    "content": "Answer only from the numbered abstract excerpts. Every sentence must end with a [n] citation matching the excerpt it came from. If the excerpts do not answer the question, reply with one sentence saying so and no citation. Do not use outside knowledge.",
                },
                {"role": "user", "content": f"Question: {question}\n\n" + "\n\n".join(blocks)},
            ],
            max_tokens=600,
        )
        return raw, route

    def _chat(self, model: str, messages: list[dict], max_tokens: int) -> str:
        url = self.settings.llm_base_url.rstrip("/") + "/chat/completions"
        headers = {"Authorization": f"Bearer {self.settings.llm_api_key}"}
        payload = {"model": model, "messages": messages, "temperature": 0.2, "max_tokens": max_tokens}
        try:
            response = httpx.post(url, json=payload, headers=headers, timeout=self.settings.llm_timeout_seconds)
            response.raise_for_status()
            content = response.json()["choices"][0]["message"].get("content")
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
            raise ModelUnavailable(f"model endpoint failed: {type(exc).__name__}") from exc
        if not isinstance(content, str) or not content.strip():
            raise ModelUnavailable("model returned empty content")
        return content.strip()
