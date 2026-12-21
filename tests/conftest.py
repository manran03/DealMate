"""Tests use their own temporary database and never the real .env services."""
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
TEMP = tempfile.mkdtemp(prefix="dealmate-test-")
os.environ["DEALMATE_VAR"] = TEMP

from dealmate import catalogue, config, extract, graph  # noqa: E402

config.LLM_BASE_URL = config.LLM_MODEL = config.LLM_API_KEY = ""
config.SEC_USER_AGENT = config.CURRENTS_API_KEY = ""
config.DB_PATH = Path(TEMP) / "graph.lbug"


@pytest.fixture(scope="session")
def answer_key():
    return json.loads((ROOT / "tests" / "answer_key.json").read_text("utf-8"))


@pytest.fixture(scope="session")
def data():
    return {p.stem: json.loads(p.read_text("utf-8")) for p in (config.DATA / "clients").glob("*.json")}


def lead(pid, name, pain, day, **extra):
    signal = {"pain": pain, "type": "programme", "quote": "A quote from the source.", "url": "https://example.com/a", "date": day,
              "title": "Headline", "source": "Google News", "method": "rules"}
    return {"id": pid, "name": name, "industry": "Banking", "contacts": [], "signals": [signal], **extra}


@pytest.fixture
def db(data):
    from datetime import date
    graph._down_until = 0
    tags, _ = extract.tag_sources(data["sources"])
    graph.load_all({n: catalogue.load(n) for n in ("pain_points", "offerings", "case_studies")}, data, tags)
    today = str(date.today())
    graph.store_scan({"at": "2026-01-01T10:00:00", "live": True, "sources": [],
                      "prospects": [lead("alpha", "Alpha Test Bank", "reconciliation", today),
                                    lead("beta", "Beta Test Bank", "reg_reporting", today)]})
