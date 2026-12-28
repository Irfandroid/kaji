import hashlib
import html
import json
import os
import re
import time
from pathlib import Path

import streamlit as st

from app import guardrails, rag
from app.cache import TTLCache
from app.config import Settings
from app.gateway import RateLimiter
from app.graph import build_graph
from app.models import ModelGateway, ModelUnavailable
from app.observability import log_event, new_request_id, request_id_var, setup_logging
from app.security import ensure_secret, seed_users, verify_login

st.set_page_config(
    page_title="Kaji research console",
    page_icon=str(Path(__file__).resolve().parent / "static" / "favicon.svg"),
    layout="wide",
    initial_sidebar_state="expanded",
)

CSS = """
<style>
:root {
  --paper: #F6F1E7;
  --card: #FCF9F2;
  --well: #EEE7DA;
  --ink: #1E1A16;
  --ink-2: #4A4238;
  --muted: #655B4E;
  --line: rgba(30, 26, 22, 0.14);
  --control: #7F7262;
  --accent: #8C2F1F;
  --accent-hover: #6F2418;
  --accent-soft: #F3E3DD;
  --ok: #2F6B4A;
  --ok-soft: #E7EFE8;
  --err: #A3271F;
  --err-soft: #F7E4E0;
  --sans: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  --mono: ui-monospace, SFMono-Regular, "Cascadia Mono", Consolas, "Liberation Mono", Menlo, monospace;
  --serif: "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, "Times New Roman", serif;
}
.stApp { background: var(--paper); color: var(--ink); }
[data-testid="stHeader"] { background: transparent; }
[data-testid="stSidebar"] { background: var(--well); border-right: 1px solid var(--line); }
[data-testid="stSidebar"] * { color: var(--ink); }
[data-testid="stSidebar"][data-collapsed="true"],
[data-testid="stSidebar"][data-collapsed="true"] *,
[data-testid="stSidebar"][aria-expanded="false"],
[data-testid="stSidebar"][aria-expanded="false"] * { visibility: hidden !important; pointer-events: none !important; }
@media (min-width: 992px) {
  [data-testid="stSidebar"]:not([data-collapsed="true"]):not([aria-expanded="false"]) { width: 264px !important; min-width: 264px !important; }
}
h1, h2, h3 { font-family: var(--serif) !important; color: var(--ink) !important; letter-spacing: -0.01em; }
p, li, label, .stMarkdown { color: var(--ink); }
[data-testid="stCaptionContainer"], .stCaption { color: var(--muted) !important; }
.sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }
[data-testid="stForm"] {
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 20px 20px 8px;
  box-shadow: 0 1px 2px rgba(30, 26, 22, 0.05);
}
.stButton > button, .stFormSubmitButton > button, .stDownloadButton > button {
  border-radius: 8px;
  border: 1px solid var(--control);
  background: var(--card);
  color: var(--ink);
  font-weight: 500;
  min-height: 44px;
  transition: background-color 140ms cubic-bezier(0.23, 1, 0.32, 1), border-color 140ms cubic-bezier(0.23, 1, 0.32, 1), color 140ms cubic-bezier(0.23, 1, 0.32, 1), transform 120ms cubic-bezier(0.23, 1, 0.32, 1);
}
.stButton > button:active, .stFormSubmitButton > button:active, .stDownloadButton > button:active { transform: scale(0.98); }
.stButton > button:hover, .stFormSubmitButton > button:hover {
  border-color: var(--ink-2);
  background: var(--well);
  color: var(--ink);
}
.stButton > button[kind="primary"], .stFormSubmitButton > button[kind="primary"] {
  background: var(--accent);
  border-color: var(--accent);
  color: #FFFFFF;
}
.stButton > button[kind="primary"]:hover, .stFormSubmitButton > button[kind="primary"]:hover {
  background: var(--accent-hover);
  border-color: var(--accent-hover);
  color: #FFFFFF;
}
.stTextInput input, .stTextArea textarea, .stSelectbox [data-baseweb="select"] > div {
  background: var(--paper) !important;
  color: var(--ink) !important;
  border-color: var(--control) !important;
  border-radius: 8px !important;
}
input, textarea { font-size: 16px !important; }
.stTextInput input, [data-baseweb="select"] > div { min-height: 44px !important; }
[data-testid="stSelectbox"] [role="combobox"], [data-testid="stSelectbox"] [role="group"] { min-height: 44px !important; }
button[aria-label="Show password"], button[aria-label="Open"], button[aria-label="Collapse sidebar"], [data-testid="stExpandSidebarButton"], [data-testid="stSidebarCollapseButton"] button {
  min-width: 44px !important;
  min-height: 44px !important;
}
.stTextInput input:focus, .stTextArea textarea:focus {
  border-color: var(--accent) !important;
  box-shadow: 0 0 0 2px rgba(140, 47, 31, 0.18) !important;
}
[data-testid="stTabs"] button { color: var(--ink-2); font-weight: 500; }
[data-testid="stTabs"] button[aria-selected="true"] { color: var(--accent); }
[data-testid="stExpander"] { background: var(--card); border-color: var(--line); }
code { font-family: var(--mono); color: var(--ink-2); background: var(--well); }
.login-brand {
  font-family: var(--serif);
  font-size: 3.4rem;
  line-height: 1.05;
  letter-spacing: -0.02em;
  color: var(--ink);
  margin: 0 0 8px;
}
.login-sub {
  font-family: var(--mono);
  font-size: 0.78rem;
  color: var(--muted);
  margin-bottom: 20px;
}
.side-brand {
  font-family: var(--serif);
  font-size: 2rem;
  line-height: 1.1;
  letter-spacing: -0.01em;
  color: var(--ink);
}
.side-kicker {
  font-family: var(--mono);
  font-size: 0.7rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--muted);
}
.page-title {
  font-family: var(--serif);
  font-size: 2.5rem;
  line-height: 1.1;
  letter-spacing: -0.02em;
  margin: 0 0 4px;
}
.page-sub {
  font-family: var(--mono);
  font-size: 0.76rem;
  color: var(--muted);
  margin-bottom: 20px;
}
.answer-card {
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 20px 24px;
  box-shadow: 0 1px 2px rgba(30, 26, 22, 0.05);
  margin: 8px 0 12px;
}
.answer-card p {
  font-family: var(--serif);
  font-size: 1.06rem;
  line-height: 1.68;
  color: var(--ink);
  margin: 0 0 12px;
}
.answer-card p:last-child { margin-bottom: 0; }
.cite {
  font-family: var(--mono);
  font-size: 0.76em;
  color: var(--accent);
  background: var(--accent-soft);
  border-radius: 4px;
  padding: 1px 4px;
  margin-left: 2px;
}
.result-status { font-family: var(--mono); font-size: 0.72rem; color: var(--muted); margin: 0 0 8px; }
.source-card {
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 16px 20px;
  margin-bottom: 12px;
  box-shadow: 0 1px 2px rgba(30, 26, 22, 0.04);
}
.source-top { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; flex-wrap: wrap; }
.source-ref {
  font-family: var(--mono);
  font-size: 0.78rem;
  color: var(--accent);
  background: var(--accent-soft);
  border-radius: 4px;
  padding: 2px 6px;
}
.mono { font-family: var(--mono); font-size: 0.76rem; color: var(--muted); }
.source-score { font-family: var(--mono); font-size: 0.72rem; color: var(--muted); margin-left: auto; }
.source-title {
  font-family: var(--serif);
  font-size: 1.18rem;
  line-height: 1.3;
  color: var(--ink) !important;
  text-decoration: none !important;
  display: block;
  margin-bottom: 8px;
}
.source-title:hover { color: var(--accent) !important; text-decoration: underline !important; }
.source-authors { font-size: 0.88rem; color: var(--ink-2); margin-bottom: 8px; }
.source-meta { font-family: var(--mono); font-size: 0.72rem; color: var(--muted); }
.panel {
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 16px 20px;
  margin-bottom: 12px;
}
.panel-title {
  font-family: var(--mono);
  font-size: 0.7rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--muted);
  margin-bottom: 8px;
}
.panel pre {
  font-family: var(--mono);
  font-size: 0.78rem;
  line-height: 1.55;
  color: var(--ink-2);
  white-space: pre-wrap;
  margin: 0;
}
.kv { display: grid; grid-template-columns: 150px 1fr; gap: 8px 12px; font-size: 0.86rem; }
.kv dt { font-family: var(--mono); font-size: 0.74rem; color: var(--muted); }
.kv dd { margin: 0; color: var(--ink); overflow-wrap: anywhere; }
.side-stat {
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 12px 16px;
  margin-bottom: 12px;
}
.side-stat .label { font-family: var(--mono); font-size: 0.68rem; letter-spacing: 0.06em; text-transform: uppercase; color: var(--muted); }
.side-stat .value { font-family: var(--serif); font-size: 1.15rem; color: var(--ink); margin-top: 2px; }
.steps-table { width: 100%; border-collapse: collapse; font-size: 0.84rem; }
.steps-table th { text-align: left; font-family: var(--mono); font-size: 0.68rem; letter-spacing: 0.06em; text-transform: uppercase; color: var(--muted); border-bottom: 1px solid var(--line); padding: 8px; }
.steps-table td { padding: 8px; border-bottom: 1px solid var(--line); color: var(--ink-2); vertical-align: top; }
.steps-table td:first-child, .steps-table td:last-child { font-family: var(--mono); font-size: 0.74rem; white-space: nowrap; }
.footer-note { font-family: var(--mono); font-size: 0.68rem; color: var(--muted); margin-top: 24px; }
@media (prefers-reduced-motion: reduce) {
  [data-testid="stSidebar"], [data-testid="stSidebar"] * { transition: none !important; }
  .stButton > button, .stFormSubmitButton > button, .stDownloadButton > button { transition: background-color 140ms cubic-bezier(0.23, 1, 0.32, 1), border-color 140ms cubic-bezier(0.23, 1, 0.32, 1), color 140ms cubic-bezier(0.23, 1, 0.32, 1); }
  .stButton > button:active, .stFormSubmitButton > button:active, .stDownloadButton > button:active { transform: none; }
}
</style>
"""

EXAMPLES = [
    "What methods study quantum entanglement?",
    "How do graph decomposition algorithms certify sparsity?",
    "How does dark matter affect galaxy evolution?",
]

PUBLIC_DEMO = os.environ.get("KAJI_PUBLIC_DEMO", "1").strip().lower() not in {"0", "false", "no", "off"}


@st.cache_resource(show_spinner=False)
def bootstrap():
    settings = Settings()
    if PUBLIC_DEMO:
        settings.llm_base_url = ""
        settings.llm_api_key = ""
    setup_logging()
    ensure_secret(settings)
    users = seed_users(settings)
    rag.init_db(settings.db_path)
    docs = rag.doc_count(settings.db_path)
    if docs == 0 and Path(settings.dataset_path).exists():
        docs = rag.ingest_jsonl(settings.db_path, settings.dataset_path)
        log_event("corpus.ingested", docs=docs, source=settings.dataset_path)
    gateway = ModelGateway(settings)
    graph = build_graph(gateway, settings.db_path)
    cache = TTLCache()
    limiter = RateLimiter(settings.rate_limit_per_minute)
    log_event("app.started", docs=docs, model_route=gateway.mode, public_demo=PUBLIC_DEMO)
    return settings, users, gateway, graph, cache, limiter, docs


def run_query(settings, graph, cache, limiter, user, role, question, top_k):
    question = question.strip()
    if len(question) < 3:
        return None, "Question must be at least 3 characters."
    if len(question) > 1000:
        return None, "Question must be 1000 characters or fewer."

    allowed, retry_after = limiter.allow(f"{role}:{user}:query")
    if not allowed:
        return None, f"Question limit reached. Try again in {retry_after} seconds."

    request_id = new_request_id()
    token = request_id_var.set(request_id)
    started = time.perf_counter()
    try:
        check = guardrails.check_input(question)
        log_event(
            "guardrails.input",
            blocked=check.blocked,
            injection_score=check.injection_score,
            pii_redacted=check.pii_redacted,
            flags=check.flags,
        )
        if check.blocked:
            return {
                "blocked": True,
                "answer": "",
                "citations": [],
                "trace": {"plan": [], "route": "-", "steps": []},
                "guardrails": {
                    "input": {
                        "pii_redacted": check.pii_redacted,
                        "injection_score": check.injection_score,
                        "blocked": True,
                        "flags": check.flags,
                    },
                    "output": {},
                },
                "latency_ms": int((time.perf_counter() - started) * 1000),
                "request_id": request_id,
            }, None

        cache_key = hashlib.sha256(f"{role}|{check.text}|{top_k}".encode()).hexdigest()
        result = cache.get(cache_key)
        cache_hit = result is not None
        if not cache_hit:
            try:
                result = graph.invoke({"question": check.text, "top_k": top_k, "steps": []})
            except ModelUnavailable as exc:
                log_event("model.unavailable", error=str(exc))
                return None, "Model provider unavailable. Try again or use local mode."
            cache.set(cache_key, result)

        output = result.get("grounding", {})
        citations = result.get("citations", [])
        answer = result.get("answer", "")
        if not citations:
            answer = "No abstracts matched this question. Try more specific terms."
        response = {
            "blocked": False,
            "answer": answer,
            "citations": citations,
            "trace": {
                "plan": result.get("plan", []),
                "route": result.get("route", "local"),
                "steps": result.get("steps", []),
            },
            "guardrails": {
                "input": {
                    "pii_redacted": check.pii_redacted,
                    "injection_score": check.injection_score,
                    "blocked": False,
                    "flags": check.flags,
                },
                "output": output,
            },
            "latency_ms": int((time.perf_counter() - started) * 1000),
            "request_id": request_id,
            "_cache_hit": cache_hit,
        }
        log_event(
            "query.done",
            route=response["trace"]["route"],
            citations=len(response["citations"]),
            grounded=output.get("grounded"),
            latency_ms=response["latency_ms"],
            cache_hit=cache_hit,
        )
        return response, None
    finally:
        request_id_var.reset(token)


def answer_html(text):
    paragraphs = [p.strip() for p in html.escape(text).splitlines() if p.strip()]
    rendered = []
    for paragraph in paragraphs:
        paragraph = re.sub(r"\[(\d+)\]", r'<span class="cite">[\1]</span>', paragraph)
        rendered.append(f"<p>{paragraph}</p>")
    return "".join(rendered) or "<p>No answer.</p>"


def flags_text(flags):
    return ", ".join(flags) if flags else "-"


def render_login(users, settings):
    st.markdown(CSS, unsafe_allow_html=True)
    _, center, _ = st.columns([1, 1.15, 1])
    with center:
        st.markdown(
            '<h1 class="login-brand">Kaji</h1>'
            '<div class="login-sub">RESEARCH CONSOLE OVER ARXIV ABSTRACTS</div>',
            unsafe_allow_html=True,
        )
        with st.form("login_form"):
            username = st.text_input("Username", placeholder="viewer", autocomplete="username")
            password = st.text_input("Password", type="password", autocomplete="current-password")
            submitted = st.form_submit_button("Sign in", type="primary", use_container_width=True)
        if submitted:
            role = verify_login(users, username.strip(), password)
            if role:
                st.session_state.user = username.strip()
                st.session_state.role = role
                st.session_state.pop("result", None)
                log_event("auth.login", username=username.strip(), role=role)
                st.rerun()
            else:
                st.error("Incorrect username or password.")
        st.caption("Demo accounts: viewer, analyst, admin.")


def render_result(result):
    citations = result.get("citations", [])
    if result.get("blocked"):
        st.error("Query blocked by input guardrail: prompt injection pattern detected.")
    else:
        grounded = bool(result.get("guardrails", {}).get("output", {}).get("grounded"))
        if not citations:
            status = "no matches"
        elif grounded:
            status = "grounded"
        else:
            status = "not grounded"
        source_word = "source" if len(citations) == 1 else "sources"
        st.markdown(f'<div class="result-status">{status} · {len(citations)} {source_word}</div>', unsafe_allow_html=True)
        st.markdown(f'<div class="answer-card">{answer_html(result.get("answer", ""))}</div>', unsafe_allow_html=True)

    tab_sources, tab_trace, tab_guard = st.tabs(["Sources", "Trace", "Guardrails"])
    with tab_sources:
        if not citations:
            st.caption("No matching sources.")
        for citation in citations:
            ref = html.escape(str(citation.get("ref", "")))
            arxiv_id = html.escape(str(citation.get("id", "")))
            title = html.escape(str(citation.get("title", "")))
            authors = html.escape(str(citation.get("authors", "")))
            categories = html.escape(" · ".join(citation.get("categories", [])))
            score = html.escape(str(citation.get("score", "")))
            url = html.escape(str(citation.get("url", "")))
            st.markdown(
                f'<div class="source-card">'
                f'<div class="source-top"><span class="source-ref">[{ref}]</span>'
                f'<span class="mono">{arxiv_id}</span>'
                f'<span class="source-score">score {score}</span></div>'
                f'<a class="source-title" href="{url}" target="_blank" rel="noopener noreferrer">{title}</a>'
                f'<div class="source-authors">{authors}</div>'
                f'<div class="source-meta">{categories}</div>'
                f'</div>',
                unsafe_allow_html=True,
            )
    with tab_trace:
        trace = result.get("trace", {})
        route = html.escape(str(trace.get("route", "-")))
        latency = html.escape(str(result.get("latency_ms", "-")))
        cache_hit = "yes" if result.get("_cache_hit") else "no"
        request_id = html.escape(str(result.get("request_id", "-")))
        st.markdown(
            '<div class="panel"><div class="panel-title">Request</div><dl class="kv">'
            f'<dt>route</dt><dd>{route}</dd>'
            f'<dt>latency_ms</dt><dd>{latency}</dd>'
            f'<dt>cache_hit</dt><dd>{cache_hit}</dd>'
            f'<dt>request_id</dt><dd>{request_id}</dd>'
            '</dl></div>',
            unsafe_allow_html=True,
        )
        st.markdown(
            f'<div class="panel"><div class="panel-title">Plan</div>'
            f'<pre>{html.escape(json.dumps(trace.get("plan", []), ensure_ascii=False, indent=2))}</pre></div>',
            unsafe_allow_html=True,
        )
        steps = trace.get("steps", [])
        rows = "".join(
            f'<tr><td>{html.escape(str(step.get("stage", "")))}</td>'
            f'<td>{html.escape(str(step.get("detail", "")))}</td>'
            f'<td>{html.escape(str(step.get("ms", "")))} ms</td></tr>'
            for step in steps
        )
        st.markdown(
            f'<div class="panel"><div class="panel-title">Steps</div>'
            f'<table class="steps-table"><thead><tr><th>Stage</th><th>Detail</th><th>Time</th></tr></thead>'
            f'<tbody>{rows or "<tr><td colspan=3>-</td></tr>"}</tbody></table></div>',
            unsafe_allow_html=True,
        )
    with tab_guard:
        guard = result.get("guardrails", {})
        input_g = guard.get("input", {})
        output_g = guard.get("output", {})
        left, right = st.columns(2)
        with left:
            st.markdown(
                '<div class="panel"><div class="panel-title">Input</div>'
                '<dl class="kv">'
                f'<dt>blocked</dt><dd>{html.escape(str(input_g.get("blocked", "-")))}</dd>'
                f'<dt>pii_redacted</dt><dd>{html.escape(str(input_g.get("pii_redacted", "-")))}</dd>'
                f'<dt>injection_score</dt><dd>{html.escape(str(input_g.get("injection_score", "-")))}</dd>'
                f'<dt>flags</dt><dd>{html.escape(flags_text(input_g.get("flags", [])))}</dd>'
                '</dl></div>',
                unsafe_allow_html=True,
            )
        with right:
            st.markdown(
                '<div class="panel"><div class="panel-title">Output</div>'
                '<dl class="kv">'
                f'<dt>grounded</dt><dd>{html.escape(str(output_g.get("grounded", "-")))}</dd>'
                f'<dt>grounding_ratio</dt><dd>{html.escape(str(output_g.get("grounding_ratio", "-")))}</dd>'
                f'<dt>masked</dt><dd>{html.escape(str(output_g.get("masked", "-")))}</dd>'
                f'<dt>flags</dt><dd>{html.escape(flags_text(output_g.get("flags", [])))}</dd>'
                '</dl></div>',
                unsafe_allow_html=True,
            )


def main():
    settings, users, gateway, graph, cache, limiter, docs = bootstrap()

    if PUBLIC_DEMO:
        st.session_state.setdefault("user", "demo")
        st.session_state.setdefault("role", "viewer")

    if "user" not in st.session_state:
        render_login(users, settings)
        return

    st.markdown(CSS, unsafe_allow_html=True)
    user = st.session_state.user
    role = st.session_state.role

    with st.sidebar:
        st.markdown(
            '<div class="side-kicker">Reading room</div>'
            '<div class="side-brand">Kaji</div>',
            unsafe_allow_html=True,
        )
        st.caption("Public demo · read-only" if PUBLIC_DEMO else f"{user} · {role}")
        st.markdown(
            f'<div class="side-stat"><div class="label">Corpus</div>'
            f'<div class="value">{docs:,} abstracts</div></div>'
            f'<div class="side-stat"><div class="label">Model route</div>'
            f'<div class="value">{html.escape(gateway.mode)}</div></div>',
            unsafe_allow_html=True,
        )
        if gateway.mode == "local":
            st.caption("Local mode: extractive summarizer, no API key required.")
        st.divider()
        st.markdown("**Example questions**")
        for index, example in enumerate(EXAMPLES):
            if st.button(example, key=f"example_{index}", use_container_width=True):
                st.session_state.question_input = example
                st.rerun()
        if not PUBLIC_DEMO:
            st.divider()
            if st.button("Sign out", key="logout", use_container_width=True):
                for key in ("user", "role", "result", "question_input", "status_message"):
                    st.session_state.pop(key, None)
                st.rerun()

    st.markdown(
        '<h1 class="page-title">Research console</h1>'
        '<div class="page-sub">ASK ARXIV ABSTRACTS, GET AN ANSWER WITH CITATIONS AND THE AGENT TRACE</div>',
        unsafe_allow_html=True,
    )

    with st.form("query_form"):
        question = st.text_area(
            "Research question",
            key="question_input",
            height=96,
            placeholder="Example: How do RAG systems evaluate grounding?",
        )
        col_topk, col_submit = st.columns([1, 2])
        with col_topk:
            top_k = st.selectbox("Sources", options=list(range(1, 9)), index=4)
        with col_submit:
            st.write("")
            submitted = st.form_submit_button("Run question", type="primary", use_container_width=True)

    if submitted:
        with st.spinner("Searching abstracts and composing an answer..."):
            result, error = run_query(settings, graph, cache, limiter, user, role, question, top_k)
        if error:
            st.session_state.pop("result", None)
            st.session_state.status_message = error
            st.error(error)
        else:
            st.session_state.result = result
            if result.get("blocked"):
                st.session_state.status_message = "Query blocked by input guardrail."
            elif not result.get("citations"):
                st.session_state.status_message = "No matching abstracts. Try more specific terms."
            else:
                count = len(result.get("citations", []))
                source_word = "source" if count == 1 else "sources"
                st.session_state.status_message = f"Answer ready with {count} {source_word}."

    st.markdown(
        f'<div class="sr-only" role="status" aria-live="polite">{html.escape(st.session_state.get("status_message", ""))}</div>',
        unsafe_allow_html=True,
    )

    if "result" in st.session_state:
        render_result(st.session_state.result)

    st.markdown(
        '<div class="footer-note">Kaji · local arXiv corpus · numbered citations · guardrails · trace</div>',
        unsafe_allow_html=True,
    )


if __name__ == "__main__":
    main()
