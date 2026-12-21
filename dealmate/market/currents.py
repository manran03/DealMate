"""Currents API news search. Free key; headlines and a short description, one search per watchlist bank."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import httpx

from .. import config
from ..guardrails import names_in

TOPICS = "technology OR data OR digital OR modernization OR regulator OR fraud OR AI"


def skip_reason() -> str | None:
    return None if config.CURRENTS_API_KEY else "CURRENTS_API_KEY is not set"


def parse(reply: dict, watchlist: list[dict]) -> list[dict]:
    out = []
    for a in reply.get("news", []):
        day = (a.get("published") or "")[:10]
        try:
            date.fromisoformat(day)
        except ValueError:
            continue  # undated items cannot be ranked by recency
        # Only a headline match fixes the company; a mention in the body may be a passing one.
        owner = next((w for w in watchlist if names_in(a.get("title") or "", w["aliases"])), None)
        if owner and a.get("url"):
            out.append({"source": "Currents", "company": owner["name"], "title": a["title"].strip(), "url": a["url"],
                        "date": day, "text": (a.get("description") or "")[:4000], "type": "news"})
    return out


def fetch(watchlist: list[dict]) -> list[dict]:
    start = f"{date.today() - timedelta(days=60)}T00:00:00+00:00"  # the API insists on RFC 3339

    def one(w):
        reply = httpx.get("https://api.currentsapi.services/v1/search", timeout=20,
                          headers={"Authorization": f"Bearer {config.CURRENTS_API_KEY}"},
                          params={"keywords": f'"{w["aliases"][0]}"', "language": "en", "start_date": start})
        reply.raise_for_status()
        return parse(reply.json(), watchlist)
    with ThreadPoolExecutor(3) as pool:
        return [i for rows in pool.map(one, watchlist) for i in rows]
