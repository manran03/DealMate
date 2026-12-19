"""Full journeys against a temporary database."""
from datetime import date

import pytest
from fastapi.testclient import TestClient

from dealmate import deals, graph, opportunities, prospects
from dealmate.web.app import app
from save_backup import crawl

from conftest import lead

HERO, OPP = "calder-wren", "/accounts/calder-wren/opportunities/navigator"
DRAFT = f"/drafts/client/{HERO}/navigator"
pytestmark = pytest.mark.usefixtures("db")


def sign_in(user):
    client = TestClient(app)
    assert client.post("/login", data={"username": user, "password": "dealmate-demo"}).status_code == 200
    return client


def approve(client, url=DRAFT, body="Hello, shall we talk?"):
    assert client.post(url + "/prepare").status_code == 200
    return client.post(url, data={"action": "approve", "subject": "Idea", "body": body})


def deal(user, did):
    return next((d for d in graph.deals(user) if d["deal"]["id"] == did), None)


def test_planted_opportunities_rank_high_with_evidence(answer_key):
    top = opportunities.ranked("manan", HERO)[:5]
    assert len({o["offering"]["id"] for o in top} & set(answer_key["planted"])) >= 3
    assert all(o["evidence"] for o in top)
    themes = [answer_key["themes"][e["id"]] for e in top[0]["evidence"] if e["kind"] == "ticket"]
    assert themes and set(themes) == {"reconciliation"}


def test_pages_need_login():
    client = TestClient(app, follow_redirects=False)
    for url in ("/", "/accounts", OPP, "/leads", "/deals", "/drafts"):
        assert client.get(url).headers["location"] == "/login"
    assert client.post("/leads/scan").headers["location"] == "/login"


def test_every_linked_page_opens():
    for user in ("manan", "daniel"):
        pages = crawl(sign_in(user))
        assert len(pages) > 10 and set(pages.values()) == {200}


def test_second_salesperson_cannot_reach_the_first_ones_client():
    manan, daniel = sign_in("manan"), sign_in("daniel")
    approve(manan)
    did = f"client:{HERO}:navigator"
    for url in (f"/accounts/{HERO}", OPP, "/accounts/no-such-client"):
        assert daniel.get(url).status_code == 404
    for url in ("/", "/accounts", "/deals", "/drafts", "/leads"):
        page = daniel.get(url)
        assert page.status_code == 200 and "Calder" not in page.text and "CWB-" not in page.text
    assert daniel.post(DRAFT + "/prepare").status_code == 404
    assert daniel.post(DRAFT, data={"action": "approve", "subject": "x", "body": "y"}).status_code == 404
    assert daniel.post(f"/deals/{did}", data={"stage": "Won"}).status_code == 404
    assert deal("manan", did)["deal"]["stage"] == "New"


def test_draft_is_edited_approved_and_becomes_one_deal():
    manan = sign_in("manan")
    assert "Helena Marsh" in manan.get(OPP).text
    page = approve(manan, body="My edited words")
    assert "Nothing has been sent" in page.text and "My edited words" in page.text
    approve(manan)
    assert sum(d["target_id"] == HERO for d in graph.deals("manan")) == 1


def test_draft_naming_another_client_is_blocked_and_kept():
    manan = sign_in("manan")
    page = approve(manan, body="We did this for Pellworth Credit Union <b>")
    assert page.status_code == 422 and "names another Incedo client" in page.text
    assert "We did this for Pellworth Credit Union &lt;b&gt;" in page.text
    assert graph.drafts("manan")[0]["d"]["status"] == "draft" and not deal("manan", f"client:{HERO}:navigator")


def test_won_deal_lifts_matching_leads_without_the_client_name():
    manan = sign_in("manan")
    approve(manan)
    did = f"client:{HERO}:navigator"

    def scores():
        return {p["id"]: p["score"] for p in prospects.for_user("daniel")}
    before = scores()
    manan.post(f"/deals/{did}", data={"stage": "Won", "next_step": ""})
    after = scores()
    assert after["alpha"] > before["alpha"] and after["beta"] == before["beta"]
    assert "navigator" not in {o["offering"]["id"] for o in opportunities.ranked("manan", HERO)}
    lead = sign_in("daniel").get("/leads/alpha").text
    assert "Recent banking win" in lead and "Calder" not in lead
    manan.post(f"/deals/{did}", data={"stage": "Won", "next_step": "again"})
    assert scores() == after  # saving twice does not count the win twice
    manan.post(f"/deals/{did}", data={"stage": "Proposal", "next_step": ""})
    assert scores() == before


def test_only_the_claimer_can_write_to_a_lead():
    manan, daniel = sign_in("manan"), sign_in("daniel")
    url = "/drafts/prospect/alpha/navigator"
    assert manan.post(url + "/prepare").status_code == 404
    manan.post("/leads/alpha/claim")
    assert "already claimed" in daniel.post("/leads/alpha/claim").text
    assert daniel.post(url + "/prepare").status_code == 404
    assert approve(manan, url).status_code == 200
    assert deal("manan", "prospect:alpha:navigator")["is_lead"]


def test_offline_shows_saved_pages_and_refuses_changes(monkeypatch):
    manan, daniel = sign_in("manan"), sign_in("daniel")
    for url in ("/", OPP, "/leads"):
        assert manan.get(url).status_code == 200
    monkeypatch.setattr(graph, "_down_until", float("inf"))
    for url in ("/", OPP, "/leads"):
        page = manan.get(url)
        assert page.status_code == 200 and "database is offline" in page.text
    assert manan.post(DRAFT + "/prepare").status_code == 503
    assert daniel.get(OPP).status_code in (404, 503)


def test_failed_change_leaves_everything_as_it_was():
    before = graph.leads("manan")
    with pytest.raises(KeyError):
        graph.store_scan({"at": "x", "live": True, "sources": [], "prospects": [{"id": "new", "name": "New", "industry": "Banking", "contacts": [], "signals": [{"pain": "reconciliation"}]}]})
    assert graph.leads("manan") == before and graph.last_scan("manan")["at"] != "x"


def test_real_companies_never_get_concepts_or_unpublished_cases():
    today = str(date.today())
    graph.store_scan({"at": "2026-01-02T10:00:00", "live": True, "sources": [], "prospects": [
        lead("alpha", "Alpha Test Bank", "reconciliation", today), lead("pay", "Pay Test Bank", "payments_delay", today),
        lead("cloud", "Cloud Test Bank", "cloud_cost", today)]})
    found = {p["id"]: [m["offering"]["id"] for m in p["matches"]] for p in prospects.for_user("manan")}
    assert found == {"alpha": ["navigator"], "pay": ["incedopay"]}
    for pid, oid, published in (("alpha", "navigator", False), ("pay", "incedopay", True)):
        assert graph.claim("manan", pid)
        facts = deals.find("manan", "prospect", pid, oid)
        assert bool(facts["case"]) == published


def test_bad_input_is_refused():
    manan = sign_in("manan")
    assert manan.post("/deals/deal-01", data={"stage": "Nonsense"}).status_code == 404
    assert manan.post("/drafts/other/x/y/prepare").status_code == 404
    manan.post(DRAFT + "/prepare")
    assert manan.post(DRAFT, data={"action": "send", "subject": "a", "body": "b"}).status_code == 404
