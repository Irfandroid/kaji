# Architecture

Kaji implements the 11-layer agentic AI reference architecture: every layer runs in this repo, nothing is a diagram-only box.

```mermaid
flowchart TB
    FE["1. Browser UI<br/>static/index.html"] --> GW
    subgraph GW["2. Gateway middleware (app/gateway.py)"]
      RID["request id + security headers"] --> WAF["payload filter"] --> RL["rate limiter 30/min/IP"]
    end
    GW --> AUTH["3. Auth and RBAC (app/security.py)<br/>JWT HS256, bcrypt, viewer/analyst/admin"]
    AUTH --> IN["4. Input guardrails (app/guardrails.py)<br/>PII redaction, prompt-injection score"]
    IN --> CACHE["9. Cache + SQLite store<br/>app/cache.py, app/rag.py"]
    IN --> G["5. FastAPI + LangGraph (app/graph.py)"]
    G --> PLAN["6a. Planner"]
    PLAN --> RES["6b. Researcher"]
    RES --> RAG["8. RAG retrieval<br/>SQLite FTS5 bm25 over 1500 abstracts"]
    RES --> ANS["6c. Answer synthesis"]
    ANS --> MG["7. Model gateway (app/models.py)<br/>route: local | fast | strong"]
    MG --> OUT["10. Output guardrails<br/>grounding, citation check, PII mask"]
    OUT --> FE
    G -. spans and events .-> OBS["11. Observability (app/observability.py)<br/>JSON logs, request id, stage timings"]
```

## Layers mapped to code

| Layer | Where | Notes |
|---|---|---|
| 1. User / frontend | `static/index.html` | Single self-contained page, no external requests |
| 2. WAF + API gateway | `app/gateway.py` | ASGI middleware: traversal and script payload filter, body size cap, sliding-window rate limit per client IP, security headers, request id |
| 3. Auth and authorization | `app/security.py` | bcrypt password check with constant-time dummy hash for unknown users, JWT HS256 with exp and jti, role read from server store not token claims |
| 4. Input guardrails | `app/guardrails.py` | PII (email, phone, card via Luhn, national id, SSN) redacted before retrieval; weighted prompt-injection score, blocked at 0.6 |
| 5. API and orchestration | `app/main.py`, `app/graph.py` | FastAPI routes, LangGraph `StateGraph`: planner -> researcher -> answerer -> validator |
| 6. Agent roles | `app/graph.py`, `app/models.py` | Planner decomposes the question, researcher retrieves per subquery and merges by best score, answerer cites excerpts, validator gates the output |
| 7. Model gateway | `app/models.py` | Route rules: no credentials -> local extractive; LLM credentials -> `fast` for plan and single-part answers, `strong` for multi-part answers. OpenAI-compatible `/chat/completions` |
| 8. RAG and tools | `app/rag.py` | SQLite FTS5 with bm25 weights (title 8, abstract 1, authors 2, categories 1). Query requires all terms first, otherwise accepts partial matches that hit at least two terms, so one common word cannot pull noise into the context. No vector store needed for this corpus size |
| 9. Cache and DB | `app/cache.py`, `app/rag.py` | In-process TTL cache keyed by role, redacted question and top_k; SQLite for documents |
| 10. Output guardrails | `app/guardrails.py` | Citation refs validated, every cited sentence checked for term overlap with the cited abstract, PII masked, length capped |
| 11. Observability | `app/observability.py` | One JSON log line per event with `request_id`, stage timings in the response trace, `X-Request-ID` header |

## Request path for `POST /api/query`

1. Gateway middleware: request id, payload filter, body size, rate limit, security headers.
2. Auth: Bearer JWT verified, role loaded from the server store.
3. Input guardrail: PII redacted, injection score computed, blocked queries return 400 before any model or DB work.
4. Cache: the graph result (answer, citations, trace, grounding) is cached by role, redacted question and top_k. The response envelope is rebuilt per request, so latency and input-guardrail figures stay current; hits log with `cache_hit=true`.
5. LangGraph run in a threadpool: planner, researcher (FTS5), answerer (model gateway), validator (output guardrail).
6. Response: answer, numbered citations, trace of plan, route and stage timings, guardrail state, latency, request id.
7. Observability: `http.request` and `query.done` JSON lines with the same request id.

## Trust boundaries

- All user input passes the input guardrail before touching the graph. PII is redacted, not stored in cache keys.
- The model never receives credentials, user identity or raw PII; excerpts only.
- Model output is treated as untrusted text: citation refs checked, grounding measured, PII masked, then rendered escaped by the UI.
- Role checks read the server-side user store; a forged role claim in a JWT body would fail signature verification anyway, and role escalation would still need the store to agree.

## Known limits

- Rate limiter and TTL cache are in-process. Two workers mean two buckets. Swap `RateLimiter` for Redis `INCR` + `EXPIRE` and `TTLCache` for Redis `SETEX` before running more than one worker.
- Grounding is lexical term overlap, and uncited sentences with three or more content terms fail the check. It catches unsupported or misattributed sentences, not semantic contradiction. Add an entailment check when a model key is configured. A no-evidence reply is reported `grounded: false` with the `no_evidence` flag so callers can tell it apart from an unsupported answer.
- A 16-digit number is treated as an Indonesian NIK before the Luhn card check; cards written with separators still classify as CARD. A Luhn-valid unspaced 16-digit card is redacted under the ID_NUMBER label.
- The gateway payload filter inspects the URL path and query only. Question text arrives in a JSON body and is handled by the input guardrail instead.
- Request bodies are read through the middleware with a byte cap, so chunked uploads cannot bypass `KAJI_MAX_REQUEST_BYTES`. Bodies over the cap are rejected before routing.
- BM25 retrieval is lexical. Paraphrase recall is weaker than embeddings. The corpus is 1500 abstracts; add `sqlite-vec` or Qdrant when the corpus grows or recall complaints appear.
- Local extractive mode summarizes retrieved sentences; it does not reason. Set `KAJI_LLM_BASE_URL` and `KAJI_LLM_API_KEY` for real synthesis.
- Sample dataset is 1500 of 1,999,486 rows. Widen with `scripts/fetch_dataset.py --limit`.
