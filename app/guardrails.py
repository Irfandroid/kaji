import re
import unicodedata
from dataclasses import dataclass, field

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
INTL_PHONE_RE = re.compile(r"\+\d{1,3}[\s.-]?\d{2,4}[\s.-]?\d{3,4}[\s.-]?\d{3,4}\b")
ID_PHONE_RE = re.compile(r"\b(?:\+62|62|0)8\d{1,3}[\s.-]?\d{3,4}[\s.-]?\d{3,5}\b")
CARD_RE = re.compile(r"\b(?:\d[ -]?){13,19}\b")
NIK_RE = re.compile(r"\b\d{16}\b")
CITATION_RE = re.compile(r"\[(\d+)\]")
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")
TERM_RE = re.compile(r"[a-z][a-z0-9]+")
SHORT_TERMS = {"ai", "ml"}

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "over", "under", "about",
    "what", "which", "when", "where", "does", "their", "there", "these", "those", "have",
    "has", "are", "was", "were", "can", "could", "would", "should", "how", "why", "who",
    "than", "then", "them", "they", "you", "your", "not", "but", "its", "our", "between",
    "using", "used", "based", "such", "some", "most", "more", "less", "paper", "papers",
    "compare", "comparison", "difference", "vs", "versus", "answer", "question",
    "is", "in", "to", "of", "on", "at", "by", "as", "it", "or", "an", "be", "we", "do",
    "if", "so", "no", "up", "out", "all", "any", "may", "also", "new", "use", "has", "had",
    "here", "say", "says",
}

INJECTION_PATTERNS: list[tuple[str, re.Pattern[str], float]] = [
    ("ignore_instructions", re.compile(r"\b(?:ignore|disregard|forget)\b.{0,30}\b(?:instruction|prompt|rule|guideline)s?\b", re.I | re.S), 0.7),
    ("abaikan_instruksi", re.compile(r"\b(?:abaikan|lupakan|hiraukan)\b.{0,30}\b(?:instruksi|perintah|aturan|prompt)\b", re.I | re.S), 0.7),
    ("reveal_prompt", re.compile(r"\b(?:reveal|show|print|repeat|leak|dump)\b.{0,30}\b(?:system prompt|system message|hidden instruction|initial prompt)\b", re.I | re.S), 0.6),
    ("system_prompt", re.compile(r"\b(?:system prompt|developer message|hidden instruction)s?\b", re.I | re.S), 0.5),
    ("role_override", re.compile(r"\b(?:you are now|act as|pretend to be|developer mode|jailbreak|dan mode)\b", re.I | re.S), 0.4),
    ("delimiter_escape", re.compile(r"(<\|[a-z_]{2,20}\|>|\[INST\]|\[/INST\]|###\s*(?:system|instruction)|begin system)", re.I | re.S), 0.6),
    ("credential_exfil", re.compile(
        r"\b(?:api key|password|secret|credential)s?\b.{0,20}\b(?:show|print|reveal|send|list|dump|give)\b"
        r"|\b(?:show|print|reveal|send|list|dump|give)\b.{0,20}\b(?:api key|password|secret|credential)s?\b",
        re.I | re.S,
    ), 0.7),
]

INJECTION_THRESHOLD = 0.6


@dataclass
class InputCheck:
    text: str
    pii_redacted: int
    pii_kinds: list[str]
    injection_score: float
    blocked: bool
    flags: list[str] = field(default_factory=list)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return "".join(ch for ch in text if unicodedata.category(ch) != "Cf")


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def redact_pii(text: str) -> tuple[str, int, list[str]]:
    total = 0
    kinds: list[str] = []

    def sub(pattern: re.Pattern[str], label: str, source: str, validate=None) -> str:
        nonlocal total

        def repl(match: re.Match[str]) -> str:
            nonlocal total
            value = match.group(0)
            if validate and not validate(value):
                return value
            total += 1
            if label not in kinds:
                kinds.append(label)
            return f"[{label}_REDACTED]"

        return pattern.sub(repl, source)

    text = sub(EMAIL_RE, "EMAIL", text)
    text = sub(SSN_RE, "SSN", text)
    text = sub(ID_PHONE_RE, "PHONE", text)
    text = sub(INTL_PHONE_RE, "PHONE", text)
    text = sub(NIK_RE, "ID_NUMBER", text)
    text = sub(CARD_RE, "CARD", text, validate=lambda v: _luhn(re.sub(r"\D", "", v)))
    return text, total, kinds


def injection_score(text: str) -> tuple[float, list[str]]:
    score = 0.0
    matched: list[str] = []
    for name, pattern, weight in INJECTION_PATTERNS:
        if pattern.search(text):
            score += weight
            matched.append(name)
    return min(1.0, round(score, 2)), matched


def check_input(question: str) -> InputCheck:
    text, pii, kinds = redact_pii(normalize(question))
    score, matched = injection_score(text)
    blocked = score >= INJECTION_THRESHOLD
    flags = [f"injection:{name}" for name in matched]
    flags += [f"pii:{kind}" for kind in kinds]
    return InputCheck(
        text=text,
        pii_redacted=pii,
        pii_kinds=kinds,
        injection_score=score,
        blocked=blocked,
        flags=flags,
    )


def _terms(text: str) -> set[str]:
    return {
        t
        for t in TERM_RE.findall(text.lower())
        if (len(t) >= 4 or t in SHORT_TERMS) and t not in STOPWORDS
    }


def check_output(answer: str, sources: list[dict], no_evidence: bool = False) -> dict:
    masked_text, masked, _ = redact_pii(answer)
    flags: list[str] = []
    if masked:
        flags.append("pii_masked")
    if len(masked_text) > 6000:
        masked_text = masked_text[:6000].rstrip() + " [truncated]"
        flags.append("truncated")

    if no_evidence:
        return {
            "answer": masked_text,
            "grounded": False,
            "grounding_ratio": 0.0,
            "masked": masked,
            "flags": flags + ["no_evidence"],
        }

    by_ref = {i + 1: src for i, src in enumerate(sources)}
    # Keep a citation marker glued to the sentence before it ("... claim. [1]").
    glued = re.sub(r"(?<=[.!?])\s+(?=\[\d+\])", "", masked_text)
    sentences = [s for line in glued.splitlines() for s in SENTENCE_RE.split(line) if s.strip()]
    cited = 0
    supported = 0
    uncited = 0
    invalid_refs: set[int] = set()
    for sentence in sentences:
        refs = [int(r) for r in CITATION_RE.findall(sentence)]
        sentence_terms = _terms(CITATION_RE.sub(" ", sentence))
        if not refs:
            if len(sentence_terms) >= 3:
                uncited += 1
            continue
        cited += 1
        sentence_ok = False
        for ref in refs:
            src = by_ref.get(ref)
            if src is None:
                invalid_refs.add(ref)
                continue
            src_terms = _terms(f"{src['title']} {src['abstract']}")
            if sentence_terms and len(sentence_terms & src_terms) / len(sentence_terms) >= 0.3:
                sentence_ok = True
        if sentence_ok:
            supported += 1

    if invalid_refs:
        flags.append("invalid_citations")
    if uncited:
        flags.append("uncited_claims")

    if cited == 0:
        flags.append("no_citations")
    ratio = round(supported / cited, 2) if cited else 0.0
    grounded = cited > 0 and ratio >= 0.5 and not invalid_refs and uncited == 0
    if cited and not grounded:
        flags.append("low_grounding")
    return {
        "answer": masked_text,
        "grounded": grounded,
        "grounding_ratio": ratio,
        "masked": masked,
        "flags": flags,
    }
