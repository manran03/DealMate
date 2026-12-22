"""SEC EDGAR 8-K filings. Free; needs a contact.

Reads recent filings of watchlist banks, and uses full-text search to find other banks whose filings mention a need.
"""
import html
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import httpx

from .. import config

ITEMS = {"5.02": "leadership change", "2.01": "acquisition", "1.01": "programme", "2.02": "results"}  # in order of interest
SEARCHES = [("core conversion", "programme"), ("core banking", "programme"), ("digital transformation", "programme"),
            ("Chief Information Officer", "leadership change"), ("Chief Data Officer", "leadership change"), ("consent order", "regulatory")]
BANK_SIC = {"6021", "6022", "6035", "6036"}
_lock, _next = threading.Lock(), 0.0


def skip_reason() -> str | None:
    return None if config.SEC_USER_AGENT else "SEC_USER_AGENT is not set"


def _get(client: httpx.Client, url: str, **params) -> httpx.Response:
    """SEC allows 10 requests a second. Stay under it."""
    global _next
    with _lock:
        wait = _next - time.monotonic()
        _next = max(time.monotonic(), _next) + 0.13
    if wait > 0:
        time.sleep(wait)
    reply = client.get(url, params=params or None)
    reply.raise_for_status()
    return reply


def to_text(page: str) -> str:
    page = re.sub(r"(?is)<(script|style|ix:header).*?</\1>", " ", page)
    page = re.sub(r"(?i)</(p|div|tr|h\d|li)>|<br\s*/?>", "\n", page)
    text = html.unescape(re.sub(r"<[^>]+>", "", page)).replace("\xa0", " ")
    return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t]+", " ", text)).strip()


def pick(recent: dict, since: str, limit: int = 2) -> list[dict]:
    rows = []
    for form, day, acc, doc, items in zip(recent["form"], recent["filingDate"], recent["accessionNumber"],
                                          recent["primaryDocument"], recent["items"]):
        kinds = [k for k in ITEMS if k in items.split(",")]
        if form == "8-K" and day >= since and kinds:
            rows.append({"date": day, "acc": acc.replace("-", ""), "doc": doc, "item": kinds[0]})
    rows.sort(key=lambda r: list(ITEMS).index(r["item"]))
    return rows[:limit]


def clean_name(raw: str) -> str:
    """'REPUBLIC BANCORP INC /KY/  (RBCAA)  (CIK 0000921557)' -> 'Republic Bancorp Inc'"""
    name = re.sub(r"\s*/\w+/?\s*$", "", raw.split("  (")[0]).strip(" .,")
    return " ".join(w if w in ("&", "QCR", "MVB", "TFS", "BRT", "CNB", "FNB") else w.capitalize() for w in name.split()) if name.isupper() else name


def passages(text: str, phrase: str, width: int = 600, limit: int = 3) -> str:
    """The text around each mention, cut at line or sentence ends."""
    parts, end = [], 0
    for m in re.finditer(re.escape(phrase), text, re.I):
        if m.start() < end:
            continue
        start = max(end, m.start() - width)
        start = max(start, text.rfind("\n", start, m.start()) + 1, text.rfind(". ", start, m.start()) + 1)
        stops = [i for i in (text.find(". ", m.end()), text.find("\n", m.end())) if i >= 0]
        end = min(min(stops, default=len(text)) + 1, m.end() + width)
        parts.append(text[start:end].strip())
        if len(parts) == limit:
            break
    return "\n".join(parts)


def hits(reply: dict, watchlist: list[dict], limit: int = 8) -> list[dict]:
    """One filing per bank, newest first."""
    ciks, out = {w["cik"]: w["name"] for w in watchlist}, {}
    for h in sorted(reply["hits"]["hits"], key=lambda h: h["_source"]["file_date"], reverse=True):
        src = h["_source"]
        cik = int(src["ciks"][0])
        if BANK_SIC & set(src.get("sics") or []) and cik not in out and h["_id"].endswith((".htm", ".html")):
            acc, doc = h["_id"].split(":", 1)
            out[cik] = {"company": ciks.get(cik) or clean_name(src["display_names"][0]), "date": src["file_date"],
                        "url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc}"}
    return list(out.values())[:limit]


def _search(client: httpx.Client, phrase: str, kind: str, watchlist: list[dict]) -> list[dict]:
    today = date.today()
    reply = _get(client, "https://efts.sec.gov/LATEST/search-index", q=f'"{phrase}" bank', forms="8-K", dateRange="custom",
                 startdt=str(today - timedelta(days=120)), enddt=str(today)).json()
    out = []
    for h in hits(reply, watchlist):
        text = passages(to_text(_get(client, h["url"]).text), phrase)
        if text:
            out.append({**h, "source": "SEC EDGAR", "title": f"{h['company']} 8-K filing mentioning {phrase}", "text": text, "type": kind})
    return out


def _company(client: httpx.Client, w: dict) -> list[dict]:
    info = _get(client, f"https://data.sec.gov/submissions/CIK{w['cik']:010d}.json").json()
    out = []
    for f in pick(info["filings"]["recent"], str(date.today() - timedelta(days=150))):
        base = f"https://www.sec.gov/Archives/edgar/data/{w['cik']}/{f['acc']}"
        names = [x["name"] for x in _get(client, f"{base}/index.json").json()["directory"]["item"]]
        release = [n for n in names if re.search(r"ex[-_]?\w*99", n, re.I) and n.lower().endswith((".htm", ".html"))]
        for doc in [f["doc"], *release[:1]]:
            out.append({"source": "SEC EDGAR", "company": w["name"], "title": f"{w['name']} 8-K filing, item {f['item']}",
                        "url": f"{base}/{doc}", "date": f["date"], "text": to_text(_get(client, f"{base}/{doc}").text)[:7000],
                        "type": ITEMS[f["item"]]})
    return out


def fetch(watchlist: list[dict]) -> list[dict]:
    out, errors = [], []
    with httpx.Client(headers={"User-Agent": config.SEC_USER_AGENT}, timeout=12, follow_redirects=True) as client:
        def one(job):
            try:
                return job()
            except (httpx.HTTPError, KeyError, ValueError) as exc:
                errors.append(exc)
                return []
        with ThreadPoolExecutor(5) as pool:
            jobs = [lambda w=w: _company(client, w) for w in watchlist]
            jobs += [lambda s=s: _search(client, *s, watchlist) for s in SEARCHES]
            for rows in pool.map(one, jobs):
                out += rows
    if errors and not out:
        raise errors[0]
    return out


def filings_for(w: dict) -> list[dict]:
    """Recent 8-K filings of one watchlist bank. For a single-company look-up, such as the research agent's."""
    with httpx.Client(headers={"User-Agent": config.SEC_USER_AGENT}, timeout=12, follow_redirects=True) as client:
        return _company(client, w)
