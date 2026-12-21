"""Runs all sources, cleans and checks the results, saves them, and falls back to the last good scan."""
import json
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from urllib.parse import urlparse

import httpx

from .. import config, graph, prospects
from . import currents, edgar, gnews

log = logging.getLogger(__name__)
SOURCES = {"SEC EDGAR": edgar, "Google News": gnews, "Currents": currents}
MAX_AGE_DAYS = 180
_running = threading.Lock()


class ScanFailed(Exception):
    """Message is safe to show."""


def _file():
    return config.VAR / "scans" / "latest.json"


def load_saved() -> dict | None:
    for path in (_file(), config.DATA / "prospects" / "saved_scan.json"):
        if path.exists():
            return json.loads(path.read_text("utf-8"))
    return None


def restore() -> bool:
    saved = load_saved()
    if saved:
        graph.store_scan({**saved, "live": False})
    return bool(saved)


def clean(items: list[dict], today: date) -> list[dict]:
    oldest, seen, out = str(today - timedelta(days=MAX_AGE_DAYS)), set(), []
    for item in sorted(items, key=lambda i: i["date"], reverse=True):
        url = urlparse(item["url"])
        host = url.hostname or ""
        if url.scheme not in ("http", "https") or host == "linkedin.com" or host.endswith(".linkedin.com"):
            continue
        # Filings share a title, so they are told apart by link; news is syndicated, so by headline.
        key = item["url"] if item["source"] == "SEC EDGAR" else re.sub(r"\W+", "", item["title"].lower())
        if item["date"] < oldest or item["date"] > str(today + timedelta(days=1)) or key in seen:
            continue
        seen.add(key)
        out.append({**item, "id": f"r{len(out) + 1}"})
    return out


def _fetch(name: str, watchlist: list[dict]) -> tuple[dict, list[dict]]:
    module = SOURCES[name]
    if reason := module.skip_reason():
        return {"name": name, "status": "skipped", "note": reason}, []
    try:
        items = module.fetch(watchlist)
        return {"name": name, "status": "ok", "note": f"{len(items)} items"}, items
    except Exception as exc:  # one bad source must not stop the scan
        log.warning("%s failed: %s", name, type(exc).__name__)
        code = f" (HTTP {exc.response.status_code})" if isinstance(exc, httpx.HTTPStatusError) else ""
        return {"name": name, "status": "failed", "note": f"No usable answer{code}"}, []


def keep_old(new: list[dict], old: dict | None, missing: set[str], today: date) -> list[dict]:
    """Signals from sources that did not answer this time are carried over, with their own dates."""
    merged = {c["id"]: c for c in new}
    oldest = str(today - timedelta(days=MAX_AGE_DAYS))
    for c in (old or {}).get("prospects", []):
        signals = [s for s in c["signals"] if s["source"] in missing and s["date"] >= oldest]
        contacts = [k for k in c["contacts"] if k["source"] in missing]
        target = merged.get(c["id"]) or ({**c, "signals": [], "contacts": []} if signals else None)
        if target:
            merged[c["id"]] = target
            target["signals"] += signals
            target["contacts"] += [k for k in contacts if k["name"] not in {x["name"] for x in target["contacts"]}]
    return list(merged.values())


def run_live() -> dict:
    if not _running.acquire(blocking=False):
        raise ScanFailed("A scan is already running.")
    try:
        today = date.today()
        watchlist = json.loads((config.DATA / "prospects" / "watchlist.json").read_text("utf-8"))
        with ThreadPoolExecutor(len(SOURCES)) as pool:
            results = list(pool.map(lambda n: _fetch(n, watchlist), SOURCES))
        statuses = [s for s, _ in results]
        if not any(s["status"] == "ok" for s in statuses):
            raise ScanFailed("No live source answered. Showing the last saved scan.")
        found = prospects.extract(clean([i for _, items in results for i in items], today), watchlist)
        missing = {s["name"] for s in statuses if s["status"] != "ok"}
        if not found:
            raise ScanFailed("The scan found no new signals. Showing the last saved scan.")
        scan = {"at": datetime.now().isoformat(timespec="seconds"), "live": True, "sources": statuses,
                "prospects": keep_old(found, load_saved(), missing, today)}
        graph.store_scan(scan)
        _file().parent.mkdir(parents=True, exist_ok=True)
        _file().write_text(json.dumps(scan, indent=1, ensure_ascii=False), "utf-8")
        return scan
    finally:
        _running.release()
