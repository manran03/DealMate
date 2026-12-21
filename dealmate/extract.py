"""Tags text with pain points from the fixed list. Every tag needs a quote that is really in the text."""
import re
from concurrent.futures import ThreadPoolExecutor

from pydantic import BaseModel

from . import catalogue, llm
from .guardrails import quote_in_text


class Tag(BaseModel):
    source_id: str
    pain_point: str
    quote: str


class Tags(BaseModel):
    tags: list[Tag]


PROMPT = """You read records from an IT services client: tickets, status reports, meeting notes and news.
Tag each record that shows a real business problem with a pain_point id from the list.
Each pain point lists typical signs; pick the one whose signs best match the root problem.
Usually one tag per record. Add a second only when the record states a separate problem, not a knock-on effect of the first.
Skip routine requests such as access, hardware and cosmetic changes.
The quote must be copied exactly from that record's title or text, one sentence at most."""


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def full_text(source: dict) -> str:
    return f"{source['title']}\n{source['text']}"


def by_rules(text: str, limit: int = 2) -> list[tuple[str, str]]:
    """Keyword version, used when no LLM is available. Returns (pain point, sentence)."""
    found = {}
    for sentence in sentences(text):
        for pain in catalogue.load("pain_points"):
            if pain["id"] not in found and any(re.search(rf"\b{re.escape(k)}", sentence, re.I) for k in pain["keywords"]):
                found[pain["id"]] = sentence
    return list(found.items())[:limit]


def _batch(batch: list[dict]) -> tuple[list[dict], str]:
    by_id = {s["id"]: s for s in batch}
    try:
        reply = llm.ask(PROMPT, {"pain_points": catalogue.pain_list(),
                                 "records": [{k: s[k] for k in ("id", "kind", "title", "text")} for s in batch]}, Tags)
        raw, method = [(t.source_id, t.pain_point, t.quote) for t in reply.tags], "llm"
    except llm.LLMUnavailable:
        raw, method = [(s["id"], p, q) for s in batch for p, q in by_rules(full_text(s))], "rules"
    tags, seen = [], set()
    for sid, pain, quote in raw:
        ok = sid in by_id and pain in catalogue.pain_ids() and quote_in_text(quote, full_text(by_id[sid]))
        if ok and (sid, pain) not in seen:
            seen.add((sid, pain))
            tags.append({"source": sid, "pain": pain, "quote": quote.strip(), "method": method})
    return tags, method


def tag_sources(sources: list[dict], size: int = 20) -> tuple[list[dict], set[str]]:
    """Batches never mix clients, so one client's text is never in a prompt with another's."""
    batches = []
    for client in sorted({s["client"] for s in sources}):
        own = [s for s in sources if s["client"] == client]
        batches += [own[i:i + size] for i in range(0, len(own), size)]
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(_batch, batches))
    return [t for tags, _ in results for t in tags], {m for _, m in results}
