"""No database or network needed."""
import json
from datetime import date, timedelta

import httpx
import pytest

from dealmate import auth, catalogue, config, extract, graph, guardrails, llm, opportunities, prospects, scoring
from dealmate.market import currents, edgar, gnews, scan

TODAY = date(2026, 6, 1)
WATCH = [{"id": "keycorp", "name": "KeyCorp", "aliases": ["KeyCorp", "KeyBank"], "cik": 1, "industry": "Banking"}]


def ago(n):
    return str(TODAY - timedelta(days=n))


def item(**kw):
    return {"id": "r1", "source": "Google News", "company": "KeyCorp", "title": "KeyBank news", "url": "https://example.com/1", "date": ago(3),
            "text": "", "type": "news", **kw}


# ---------- scoring ----------

def test_timing_follows_renewal_date():
    values = [scoring.timing(str(TODAY + timedelta(days=d)), TODAY) for d in (-1, 0, 90, 91, 181, 366)]
    assert values == [0.5, 1.0, 1.0, 0.8, 0.6, 0.5]


def test_signal_grows_with_volume_detail_and_recency():
    def strength(kind, n, days):
        return scoring.signal_strength([{"kind": kind, "date": ago(days)}] * n, TODAY)
    assert strength("ticket", 2, 5) < strength("ticket", 9, 5) < 1
    assert strength("note", 2, 5) > strength("ticket", 2, 5) > strength("ticket", 2, 120)
    assert scoring.signal_strength([], TODAY) == 0


def test_more_past_wins_raise_similarity():
    assert scoring.similarity(0, 0) < scoring.similarity(0, 1) < scoring.similarity(1, 0) < scoring.similarity(2, 0) <= 1


# ---------- evidence ----------

def test_quote_must_be_in_the_text():
    text = "The team cleared 40 breaks\nby hand. It’s slow."
    assert guardrails.quote_in_text("cleared 40 breaks by hand", text)
    assert guardrails.quote_in_text("It's slow.", text)
    assert not guardrails.quote_in_text("cleared 50 breaks by hand", text)
    assert not guardrails.quote_in_text("", text)


def test_llm_tags_are_checked(monkeypatch):
    sources = [{"id": "T-1", "client": "a", "kind": "ticket", "title": "Late close", "text": "Nostro matching finished 5 hours late."}]
    tags = [dict(source_id="T-1", pain_point="reconciliation", quote="Nostro matching finished 5 hours late."),
            dict(source_id="T-1", pain_point="data_quality", quote="An invented quote about data."),
            dict(source_id="T-1", pain_point="not_a_pain", quote="Nostro matching finished"),
            dict(source_id="T-9", pain_point="reconciliation", quote="Nostro matching finished")]
    monkeypatch.setattr(llm, "ask", lambda *a: extract.Tags(tags=tags))
    found, methods = extract.tag_sources(sources)
    assert [(t["source"], t["pain"]) for t in found] == [("T-1", "reconciliation")] and methods == {"llm"}


def test_prompts_never_mix_clients(monkeypatch, data):
    batches = []

    def ask(_, payload, __):
        batches.append({r["id"].split("-")[0] for r in payload["records"]})
        return extract.Tags(tags=[])
    monkeypatch.setattr(llm, "ask", ask)
    extract.tag_sources(data["sources"])
    assert batches and all(len(b) == 1 for b in batches)


def gap(**kw):
    return {"offering": {"id": "x", "name": "X"}, "industry": "Banking", "sow_end": ago(-60), "cases": [], "people": [], "peers": 6,
            "peers_bought": 2, "evidence": [{"id": "T-1", "kind": "ticket", "title": "t", "text": "Real words in here.", "date": ago(2),
                                             "quote": "Real words", "pain_id": "p", "pain": "P"}], **kw}


def test_opportunity_needs_verified_evidence_and_hides_small_peer_groups():
    good = opportunities.build(gap(), TODAY)
    assert good["peers"] is None
    assert opportunities.build(gap(peers_bought=3), TODAY)["peers"] == {"bought": 3, "total": 6}
    bad = gap()
    bad["evidence"][0]["quote"] = "Made up words"
    assert opportunities.build(bad, TODAY) is None


def test_other_client_names_are_blocked():
    with pytest.raises(guardrails.Blocked) as err:
        guardrails.check_no_other_client("As we did for calder &\nWren Bank last year", ["Calder & Wren Bank"])
    assert "Calder" not in str(err.value)
    guardrails.check_no_other_client("As we did for a regional bank", ["Calder & Wren Bank"])


def test_catalogue_is_labelled():
    offers = {o["id"]: o for o in catalogue.load("offerings")}
    for o in offers.values():
        assert (o["kind"] == "concept") == (o["url"] is None) == ("(concept)" in o["name"])
        assert set(o["solves"]) <= catalogue.pain_ids()
    for c in catalogue.load("case_studies"):
        assert c["offering"] in offers and set(c["addresses"]) <= set(offers[c["offering"]]["solves"])
        assert c["summary"].startswith("Published by Incedo" if c["url"] else "Illustrative")


def test_data_is_consistent(data, answer_key):
    ids = [s["id"] for s in data["sources"]]
    assert len(ids) == len(set(ids)) == len(answer_key["themes"])
    assert not any("_theme" in s for s in data["sources"])


# ---------- LLM client ----------

def test_llm_retries_bad_json_then_caches(monkeypatch):
    monkeypatch.setattr(config, "LLM_BASE_URL", "http://llm.test/v1")
    monkeypatch.setattr(config, "LLM_MODEL", "m")
    replies = ["sorry", '```json\n{"tags": []}\n```']
    calls = []

    def post(url, **kw):
        calls.append(url)
        return httpx.Response(200, json={"choices": [{"message": {"content": replies[len(calls) - 1]}}]}, request=httpx.Request("POST", url))
    monkeypatch.setattr(httpx, "post", post)
    for _ in range(2):
        assert llm.ask("s", {"a": 1}, extract.Tags).tags == []
    assert calls == ["http://llm.test/v1/chat/completions"] * 2


# ---------- market scan ----------

def test_clean_drops_old_duplicate_future_and_linkedin_items():
    rows = scan.clean([item(), item(url="https://other.com", title="KeyBank  News!"), item(title="old", date=ago(300)),
                       item(title="future", date=ago(-9)), item(title="li", url="https://www.linkedin.com/x"),
                       item(title="js", url="javascript:alert(1)"),
                       item(source="SEC EDGAR", title="8-K", url="https://sec.gov/1"), item(source="SEC EDGAR", title="8-K", url="https://sec.gov/2")], TODAY)
    assert sorted(r["title"] for r in rows) == ["8-K", "8-K", "KeyBank news"]


def test_prospect_signals_and_people_are_checked(monkeypatch):
    items = [item(text="KeyBank appointed Jane Q. Doe as Chief Data Officer. It will replace its data warehouse."),
             item(id="r2", company=None, title="Newtown Bank plans core banking change", text="")]
    S, P = prospects.Signal, prospects.Person
    found = prospects.Found(signals=[
        S(record_id="r1", company="KeyCorp", pain_point="data_silos", signal_type="programme", quote="It will replace its data warehouse."),
        S(record_id="r1", company="KeyCorp", pain_point="legacy_core", signal_type="programme", quote="It will replace its mainframe."),
        S(record_id="r2", company="Newtown Bank", pain_point="legacy_core", signal_type="programme", quote="plans core banking change"),
        S(record_id="r2", company="Imaginary Bank", pain_point="legacy_core", signal_type="programme", quote="plans core banking change")],
        people=[P(record_id="r1", company="KeyCorp", name="Jane Q. Doe", role="Chief Data Officer", quote="appointed Jane Q. Doe as Chief Data Officer"),
                P(record_id="r1", company="KeyCorp", name="John Roe", role="Chief Data Officer", quote="appointed Jane Q. Doe as Chief Data Officer")])
    monkeypatch.setattr(llm, "ask", lambda *a: found)
    rows = {c["id"]: c for c in prospects.extract(items, WATCH)}
    assert set(rows) == {"keycorp", "newtown-bank"}
    assert [s["pain"] for s in rows["keycorp"]["signals"]] == ["data_silos"]
    assert [k["name"] for k in rows["keycorp"]["contacts"]] == ["Jane Q. Doe"]


def test_rules_find_a_named_appointment():
    rows = prospects.extract([item(text="KeyBank named Jane Doe as its new Chief Data Officer on Monday.")], WATCH)
    assert rows[0]["contacts"][0]["role"] == "Chief Data Officer"


def test_rules_ignore_accounting_wording():
    text = "See the reconciliation to GAAP later in this release.\nWe comply with Securities and Exchange Commission regulatory reporting."
    text += ("\nThe regulatory consent order was lifted and the bank moved on to growth."
             "\nMs Doe has been Chief Information Officer since 2017 and lives nearby.\nand other core conversion costs in the period.")
    assert prospects.extract([item(text=text, source="SEC EDGAR")], WATCH) == []
    need = "Results include $3.0 million of core conversion costs incurred in the quarter."
    assert prospects.extract([item(text=need, source="SEC EDGAR")], WATCH)[0]["signals"][0]["quote"] == need


def test_scan_survives_failed_sources(monkeypatch):
    stored = []
    monkeypatch.setattr(graph, "store_scan", stored.append)

    def broken(_):
        raise httpx.ConnectError("down")
    news = item(title="KeyBank plans core banking overhaul", date=str(date.today()))
    monkeypatch.setattr(gnews, "fetch", lambda w: [news])
    monkeypatch.setattr(currents, "skip_reason", lambda: "no key")
    monkeypatch.setattr(edgar, "skip_reason", lambda: None)
    monkeypatch.setattr(edgar, "fetch", broken)
    result = scan.run_live()
    assert {s["name"]: s["status"] for s in result["sources"]} == {"SEC EDGAR": "failed", "Google News": "ok", "Currents": "skipped"}
    assert len(stored) == 1

    monkeypatch.setattr(gnews, "fetch", broken)
    with pytest.raises(scan.ScanFailed):
        scan.run_live()
    assert len(stored) == 1 and scan.load_saved() == result  # the good scan is still there

    # EDGAR is back, Google News is not: the earlier Google News signal is carried over.
    filing = item(source="SEC EDGAR", title="8-K", url="https://sec.gov/9", text="KeyBank will update its data platform during the next year.", date=str(date.today()))
    monkeypatch.setattr(edgar, "fetch", lambda w: [filing])
    assert {s["source"] for s in scan.run_live()["prospects"][0]["signals"]} == {"SEC EDGAR", "Google News"}


def test_source_parsers():
    recent = {"form": ["8-K", "10-Q", "8-K"], "filingDate": ["2026-05-01", "2026-05-02", "2026-05-03"], "accessionNumber": ["1-2", "3", "4-5"],
              "primaryDocument": ["a.htm", "b.htm", "c.htm"], "items": ["2.02,9.01", "", "5.02"]}
    assert [f["item"] for f in edgar.pick(recent, "2026-01-01")] == ["5.02", "2.02"]
    def hit(cik, sic, day, doc):
        return {"_id": f"1-2:{doc}", "_source": {"ciks": [cik], "sics": [sic], "file_date": day, "display_names": ["OLD TOWN BANCORP INC /KY/  (OT)  (CIK 5)"]}}
    found = edgar.hits({"hits": {"hits": [hit("5", "6022", "2026-05-01", "a.htm"), hit("5", "6022", "2026-05-02", "b.htm"), hit("6", "4911", "2026-05-02", "c.htm")]}}, WATCH)
    assert len(found) == 1 and found[0]["company"] == "Old Town Bancorp Inc" and found[0]["url"].endswith("/5/12/b.htm")
    assert edgar.passages("Intro here. We plan a core conversion in May. Other text.", "core conversion") == "We plan a core conversion in May."
    assert edgar.to_text("<style>x</style><p>A&amp;B&nbsp;c</p><p>D</p>") == "A&B c\nD"


# ---------- login ----------

def test_login_and_tampered_cookie():
    token = auth.login("Manan", "dealmate-demo")
    assert auth.current(token)["id"] == "manan"
    assert auth.login("manan", "wrong") is None and auth.login("nobody", "dealmate-demo") is None
    assert auth.current(token[:-2] + "xx") is None and auth.current(None) is None


def test_saved_scan_is_valid_json_when_present():
    path = config.DATA / "prospects" / "saved_scan.json"
    if path.exists():
        for p in json.loads(path.read_text("utf-8"))["prospects"]:
            assert all(s["url"].startswith("http") and s["quote"] for s in p["signals"])


def test_google_news_and_currents_parsers():
    xml = ("<rss><channel>"
           "<item><title>KeyBank plans core overhaul - Reuters</title><link>https://news.example/1</link><pubDate>Sat, 30 May 2026 10:00:00 GMT</pubDate></item>"
           "<item><title>Other Bank news - AP</title><link>https://news.example/2</link><pubDate>Sat, 30 May 2026 10:00:00 GMT</pubDate></item>"
           "<item><title>KeyBank undated - AP</title><link>https://news.example/3</link></item>"
           "</channel></rss>")
    rows = gnews.parse(xml, WATCH)
    assert [(r["company"], r["title"], r["date"]) for r in rows] == [("KeyCorp", "KeyBank plans core overhaul", "2026-05-30")]
    rows = currents.parse({"news": [{"title": "KeyBank hires CDO", "url": "https://n.example/1", "published": "2026-05-30 10:00:00 +0000", "description": "d"},
                                    {"title": "Markets rally", "url": "https://n.example/2", "published": "2026-05-30 10:00:00 +0000"},
                                    {"title": "KeyBank undated", "url": "https://n.example/3"}]}, WATCH)
    assert [(r["title"], r["date"], r["source"]) for r in rows] == [("KeyBank hires CDO", "2026-05-30", "Currents")]
