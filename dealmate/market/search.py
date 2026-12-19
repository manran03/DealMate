"""Tavily news search. Finds companies beyond the watchlist."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from email.utils import parsedate_to_datetime

import httpx

from .. import config
from ..guardrails import names_in

QUERIES = ["bank core banking modernization program", "bank appoints chief data officer", "bank appoints chief information officer",
           "bank consent order data risk management", "regional bank artificial intelligence fraud investment",
           "bank digital account opening overhaul"]


def skip_reason() -> str | None:
    return None if config.TAVILY_API_KEY else "TAVILY_API_KEY is not set"


def _day(value: str | None) -> str | None:
    try:
        return str(parsedate_to_datetime(value).date())
    except (TypeError, ValueError):
        pass
    try:
        return str(date.fromisoformat((value or "")[:10]))
    except ValueError:
        return None


def parse(reply: dict, watchlist: list[dict]) -> list[dict]:
    out = []
    for r in reply.get("results", []):
        day = _day(r.get("published_date"))
        if day:  # undated results cannot be ranked by recency
            # Only a headline match fixes the company; a mention in the body may be a passing one.
            owner = next((w for w in watchlist if names_in(r["title"], w["aliases"])), None)
            out.append({"source": "Web search", "company": owner["name"] if owner else None, "title": r["title"], "url": r["url"],
                        "date": day, "text": (r.get("content") or "")[:4000], "type": "news"})
    return out


def fetch(watchlist: list[dict]) -> list[dict]:
    def one(query):
        reply = httpx.post("https://api.tavily.com/search", timeout=20, headers={"Authorization": f"Bearer {config.TAVILY_API_KEY}"},
                           json={"query": query, "topic": "news", "days": 60, "max_results": 8, "exclude_domains": ["linkedin.com"]})
        reply.raise_for_status()
        return parse(reply.json(), watchlist)
    with ThreadPoolExecutor(3) as pool:
        return [item for rows in pool.map(one, QUERIES) for item in rows]
