"""New-client engine: turns fetched public items into verified signals, then ranks companies."""
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Literal

from pydantic import BaseModel

from . import catalogue, graph, llm, scoring
from .extract import by_rules, sentences
from .guardrails import names_in, quote_in_text

SignalType = Literal["programme", "leadership change", "regulatory", "acquisition", "results", "news"]


class Signal(BaseModel):
    record_id: str
    company: str
    pain_point: str
    signal_type: SignalType
    quote: str


class Person(BaseModel):
    record_id: str
    company: str
    name: str
    role: str
    quote: str


class Found(BaseModel):
    signals: list[Signal]
    people: list[Person]


PROMPT = """You read public news and filings to find banks and financial firms that may need IT services.
signals: a current or planned business or technology need of a bank or financial firm, with a pain_point id from the list
(each lists typical signs). Count: cyber incidents or breaches, new or growing technology, AI, data, digital or payments
initiatives, higher technology spend, consent orders still in force, and newly appointed technology, data or risk leaders. Skip:
- work that is finished, completed, remediated or lifted, and costs already spent on past projects;
- stock, rating, dividend, earnings-date and sponsorship news; lawsuits about single customers;
- launches of new customer features or products, which show the bank is already delivering, not a need;
- technology vendors, consultancies, boilerplate, risk-factor wording, accounting reconciliations and generic statements.
If nothing fits a record, return nothing for it.
people: technology, data, digital, operations, risk, payments or innovation leaders that a record names in a current or newly
appointed role at that company. Full first and last name only. Skip directors, board members, finance and accounting roles.
Use the record's company when it is given, otherwise the company's name as written in the record.
Every quote must be copied exactly from the record, one sentence at most. A person's quote must contain the name and the role."""

# Headlines about markets, not needs. Dropped before the model sees them, which also saves tokens.
ROUTINE = re.compile(r"dividend|price target|stock price|share price|\bshares?\b|\bstocks?\b|rating|options chain|\bcharts?\b|"
                     r"earnings|results|\bQ[1-4]\b|stadium|\bpark\b|outperform|underperform|initiates|maintains|reaffirms|"
                     r"upgraded|downgraded|prime (?:lending )?rate|\bROTCE\b|valuation|investment case|fair value|form 8-k|"
                     r"\bquote\b|food drive|investors?\b|attorneys|class action|board of directors|\(\w+\) is getting|"
                     r"\bmarket\b|ideas\b|grants?\b|celebrat|body|medical|police|sheriff|\| news$", re.I)

# Wording in filings that looks like a current need but is not: accounting, legal or already finished.
BOILERPLATE = re.compile(r"gaap|forward-looking|securities and exchange|exhibit|risk factors|reconciliation of|complet|successful|terminat|lifted|have implemented|has implemented", re.I)
NEW_ROLE = re.compile(r"appoint|\bnamed\b|promot|\bhired?\b|joins|will join|succeed", re.I)

ROLE = r"(?:Chief [A-Z][A-Za-z&]+(?: [A-Z][A-Za-z&]+){0,3} Officer|Head of [A-Z][A-Za-z&]+(?: [A-Z][A-Za-z&]+){0,2})"
APPOINTED = re.compile(
    r"(?:[Aa]ppoint\w*|[Nn]ame[sd]|[Pp]romot\w*)\s+([A-Z][a-z]+(?: [A-Z]\.)?(?: [A-Z][A-Za-z'-]+){1,2})\s+"
    rf"(?:as|to)\s+(?:its\s+|the\s+)?(?:new\s+)?({ROLE})")


def _text(item: dict) -> str:
    return f"{item['title']}\n{item['text']}"


def _current(sentence: str, year: int) -> bool:
    """A full sentence about now: no fragments, finished work, past years or old biographies."""
    return (40 < len(sentence) < 400 and sentence[-1] in ".!?" and not re.match(r"[a-z(]", sentence)
            and len(re.findall(r"[$%]", sentence)) <= 3  # slide text full of figures
            and not BOILERPLATE.search(sentence) and all(int(y) >= year for y in re.findall(r"\b(?:19|20)\d\d\b", sentence))
            and not (re.search(r"Chief \w+ Officer", sentence) and not NEW_ROLE.search(sentence)))


def _rules(batch: list[dict]) -> Found:
    """Keyword version, used when no LLM is available. Only for companies already on the watchlist."""
    signals, people = [], []
    for item in batch:
        if not item["company"]:
            continue
        # Headlines are kept whole; filing text must be a full sentence, which drops table and slide fragments.
        useful = "\n".join(s for s in sentences(item["text"]) if _current(s, int(item["date"][:4])))
        for pain, quote in by_rules(f"{item['title']}\n{useful}" if item["source"] != "SEC EDGAR" else useful):
            signals.append(Signal(record_id=item["id"], company=item["company"], pain_point=pain, signal_type=item["type"], quote=quote))
        for m in APPOINTED.finditer(_text(item)):
            people.append(Person(record_id=item["id"], company=item["company"], name=m[1], role=m[2], quote=m[0]))
    return Found(signals=signals, people=people)


def _batch(batch: list[dict]) -> tuple[Found, str]:
    try:
        return llm.ask(PROMPT, {"pain_points": catalogue.pain_list(),
                                "records": [{k: i[k] for k in ("id", "company", "title", "text")} for i in batch]}, Found), "llm"
    except llm.LLMUnavailable:
        return _rules(batch), "rules"


def batches(items: list[dict], budget: int = 14000, most: int = 30) -> list[list[dict]]:
    """Fills each call up to a text budget: headlines are short, so one call can take many."""
    out, cur, used = [], [], 0
    for item in items:
        size = len(item["title"]) + len(item["text"])
        if cur and (used + size > budget or len(cur) >= most):
            out.append(cur)
            cur, used = [], 0
        cur.append(item)
        used += size
    return out + [cur] if cur else out


def extract(items: list[dict], watchlist: list[dict]) -> list[dict]:
    """Returns companies with checked signals and contacts. Anything that fails a check is dropped."""
    items = [i for i in items if i["source"] == "SEC EDGAR" or not ROUTINE.search(i["title"])]
    by_id = {i["id"]: i for i in items}
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(_batch, batches(items)))
    companies: dict[str, dict] = {}

    def company(item: dict, name: str) -> dict | None:
        if item["company"]:
            known, name = next((w for w in watchlist if w["name"] == item["company"]), None), item["company"]
        else:
            known = next((w for w in watchlist if names_in(name, [*w["aliases"], w["name"]])), None)
        if known:
            key, name = known["id"], known["name"]
        else:
            key = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
            if not key or not names_in(_text(item), [name]):
                return None
        return companies.setdefault(key, {"id": key, "name": name, "industry": "Banking", "signals": [], "contacts": []})

    for found, method in results:
        for s in found.signals:
            item = by_id.get(s.record_id)
            if not item or s.pain_point not in catalogue.pain_ids() or not quote_in_text(s.quote, _text(item)):
                continue
            c = company(item, s.company)
            if c and not any(x["pain"] == s.pain_point and x["url"] == item["url"] for x in c["signals"]):
                c["signals"].append({"pain": s.pain_point, "type": s.signal_type, "quote": s.quote.strip(" \n•◼-–"), "url": item["url"],
                                     "date": item["date"], "title": item["title"], "source": item["source"], "method": method})
        for p in found.people:
            item = by_id.get(p.record_id)
            if not item or not quote_in_text(p.quote, _text(item)) or not (names_in(p.quote, [p.name]) and names_in(p.quote, [p.role])):
                continue
            c = company(item, p.company)
            if c and not any(x["name"] == p.name for x in c["contacts"]):
                c["contacts"].append({"name": p.name, "role": p.role, "quote": p.quote.strip(), "url": item["url"], "source": item["source"]})
    return [c for c in companies.values() if c["signals"]]


def rank(rows: list[dict], today: date | None = None) -> list[dict]:
    today = today or date.today()
    out = []
    for row in rows:
        matches = []
        for m in row["matches"]:
            strength, recency = scoring.prospect_strength(m["signals"], today)
            same = sum(c["same"] for c in m["cases"])
            sim = scoring.similarity(same, len(m["cases"]) - same)
            matches.append({**m, "strength": strength, "recency": recency, "similarity": sim, "wins": len(m["cases"]),
                            "score": round(100 * strength * recency * sim),
                            "signals": sorted(m["signals"], key=lambda s: s["date"], reverse=True),
                            "case": max(m["cases"], key=lambda c: (bool(c["url"]), c["won"], c["same"]), default=None)})
        if matches:
            matches.sort(key=lambda m: (-m["score"], -m["strength"], m["offering"]["id"]))
            out.append({**row, "matches": matches, "best": matches[0], "score": matches[0]["score"]})
    return sorted(out, key=lambda p: (-p["score"], p["name"]))


def for_user(uid: str) -> list[dict]:
    return rank(graph.leads(uid))
