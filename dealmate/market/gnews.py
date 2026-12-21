"""Google News RSS. Free, no key, headlines only. One search per watchlist bank."""
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime

import httpx

from ..guardrails import names_in

TOPICS = '(technology OR data OR digital OR modernization OR regulator OR fraud OR "chief information officer" OR "artificial intelligence")'


def skip_reason() -> str | None:
    return None


def parse(xml: str, watchlist: list[dict]) -> list[dict]:
    out = []
    for item in ET.fromstring(xml).iterfind("./channel/item"):
        title, link, stamp = (item.findtext(k) or "" for k in ("title", "link", "pubDate"))
        try:
            day = str(parsedate_to_datetime(stamp).date())
        except (TypeError, ValueError):
            continue  # undated items cannot be ranked by recency
        headline = title.rsplit(" - ", 1)[0].strip()  # Google appends " - Publisher"
        owner = next((w for w in watchlist if names_in(headline, w["aliases"])), None)
        if owner and link:
            out.append({"source": "Google News", "company": owner["name"], "title": headline, "url": link,
                        "date": day, "text": "", "type": "news"})
    return out


def fetch(watchlist: list[dict]) -> list[dict]:
    def one(w):
        time.sleep(0.3)
        reply = httpx.get("https://news.google.com/rss/search", timeout=20, follow_redirects=True,
                          headers={"User-Agent": "Mozilla/5.0 (compatible; DealMate/1.0)"},
                          params={"q": f'"{w["aliases"][0]}" {TOPICS} when:60d', "hl": "en-US", "gl": "US", "ceid": "US:en"})
        reply.raise_for_status()
        return parse(reply.text, watchlist)
    with ThreadPoolExecutor(3) as pool:
        return [i for rows in pool.map(one, watchlist) for i in rows]
