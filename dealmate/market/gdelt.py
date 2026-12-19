"""GDELT news search. Free, headlines only, at most one request every five seconds."""
import time

import httpx

from ..guardrails import names_in

TOPICS = '(technology OR data OR digital OR modernization OR regulator OR fraud OR "chief information officer" OR "artificial intelligence")'


def skip_reason() -> str | None:
    return None


def parse(reply: dict, watchlist: list[dict]) -> list[dict]:
    out = []
    for a in reply.get("articles", []):
        owner = next((w for w in watchlist if names_in(a["title"], w["aliases"])), None)
        if owner:
            day = a["seendate"]
            out.append({"source": "GDELT", "company": owner["name"], "title": a["title"].strip(), "url": a["url"],
                        "date": f"{day[:4]}-{day[4:6]}-{day[6:8]}", "text": "", "type": "news"})
    return out


def fetch(watchlist: list[dict]) -> list[dict]:
    names = " OR ".join(f'"{w["aliases"][0]}"' for w in watchlist if "&" not in w["aliases"][0])
    params = {"query": f"({names}) {TOPICS} sourcelang:english", "mode": "artlist", "format": "json",
              "maxrecords": 100, "timespan": "2months", "sort": "datedesc"}
    for attempt in range(2):
        if attempt:
            time.sleep(6)
        reply = httpx.get("https://api.gdeltproject.org/api/v2/doc/doc", params=params, timeout=20)
        if reply.status_code != 429:
            break
    reply.raise_for_status()
    return parse(reply.json(), watchlist)
