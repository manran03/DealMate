"""The research agent, driven by a scripted model so every run is the same. Nothing here calls a real model."""
import pytest
from fastapi.testclient import TestClient

from dealmate import agent, deals, graph, llm, opportunities
from dealmate.agent.schemas import Action
from dealmate.agent.tools import Toolbox
from dealmate.extract import sentences
from dealmate.web.app import app

HERO = "calder-wren"
MANAN, DANIEL = {"id": "manan", "name": "Manan Ranka", "role": "account manager"}, {"id": "daniel", "name": "Daniel", "role": "account manager"}
pytestmark = pytest.mark.usefixtures("db")


def script(monkeypatch, *actions):
    """The model says each action in turn. Drafting falls back to the template, as it does without a model."""
    steps = iter(actions)

    def ask(system, data, model):
        if model is not Action:
            raise llm.LLMUnavailable("test")
        step = next(steps)
        return Action(**(step(data) if callable(step) else step))
    monkeypatch.setattr(llm, "ask", ask)
    monkeypatch.setattr(llm, "configured", lambda: True)


def deal_ids():
    return {d["deal"]["id"] for d in graph.deals("manan")}


def navigator():
    return next(o for o in opportunities.ranked("manan", HERO) if o["offering"]["id"] == "navigator")


def sign_in(user):
    client = TestClient(app)
    assert client.post("/login", data={"username": user, "password": "dealmate-demo"}).status_code == 200
    return client


def test_agent_researches_saves_a_draft_and_keeps_only_verified_quotes(monkeypatch):
    real = navigator()["evidence"][0]
    script(monkeypatch,
           {"action": "list_opportunities", "reason": "see what is open"},
           {"action": "read_record", "args": {"id": real["id"]}},
           {"action": "save_draft", "args": {"offering_id": "navigator"}},
           {"action": "finish", "args": {"summary": "Reconciliation keeps breaking.", "offering_id": "navigator", "next_step": "Book a call.",
                                         "quotes": [{"record_id": real["id"], "quote": real["quote"]},
                                                    {"record_id": real["id"], "quote": "This sentence was invented by the model."},
                                                    {"record_id": "NOPE-1", "quote": real["quote"]}]}})
    before = deal_ids()
    result = agent.run(MANAN, "client", HERO)
    assert result["ok"] and result["stopped"] == "finished" and [s["action"] for s in result["steps"]][:2] == ["list_opportunities", "read_record"]
    assert [q["quote"] for q in result["quotes"]] == [real["quote"]] and result["dropped"] == 2
    assert result["offering"]["id"] == "navigator" and result["drafts"]
    draft = next(d["d"] for d in graph.drafts("manan") if d["d"]["id"] == f"manan:client:{HERO}:navigator")
    assert draft["status"] == "draft"  # waiting for a person
    assert deal_ids() == before  # the agent cannot approve, so no deal is created
    assert any(a["text"].startswith("Agent:") for a in graph.activity("manan", HERO))
    assert agent.last_run("manan", "client", HERO)["summary"] == result["summary"]


def test_a_looping_model_is_stopped(monkeypatch):
    script(monkeypatch, *[{"action": "get_renewal"}] * 20)
    result = agent.run(MANAN, "client", HERO)
    assert result["stopped"] == "step limit" and len(result["steps"]) == 8 and result["quotes"] == []
    assert "already did this" in result["steps"][1]["result"].lower()


def test_the_agent_has_no_way_to_approve_send_or_claim():
    before = deal_ids()
    box = Toolbox(MANAN, "client", HERO)
    assert not {"approve", "send", "send_email", "claim", "move_deal", "create_deal"} & set(box.tools)
    assert "unknown action" in box.call("approve", {"action": "approve"})
    assert deal_ids() == before


def test_the_second_salesperson_cannot_investigate_the_first_ones_client(monkeypatch):
    script(monkeypatch, {"action": "finish", "args": {"summary": "x"}})
    with pytest.raises(agent.NotFound):
        agent.run(DANIEL, "client", HERO)
    daniel = sign_in("daniel")
    assert daniel.post(f"/accounts/{HERO}/investigate").status_code == 404
    assert daniel.post("/accounts/no-such-client/investigate").status_code == 404
    assert agent.last_run("daniel", "client", HERO) is None


def test_the_agent_never_overwrites_a_draft_a_person_may_have_edited():
    assert deals.prepare(MANAN, "client", HERO, "navigator")
    graph.save_draft("manan", "client", HERO, "navigator", {"body": "My own wording.", "status": "approved"})
    box = Toolbox(MANAN, "client", HERO)
    box.call("list_opportunities", {})
    assert "already exists" in box.call("save_draft", {"offering_id": "navigator"})
    assert next(d["d"] for d in graph.drafts("manan"))["body"] == "My own wording."


def test_notes_and_conclusions_that_name_another_client_are_blocked():
    box = Toolbox(MANAN, "client", HERO)
    assert "names another" in box.call("log_note", {"text": "Same issue as Pellworth Credit Union."}).lower()
    done = box.conclude({"summary": "Pellworth Credit Union had this too.", "next_step": "Call them."})
    assert "withheld" in done["summary"] and done["next_step"] == ""
    assert not any(a["text"].startswith("Agent:") for a in graph.activity("manan", HERO))


def test_a_quote_must_come_from_text_the_agent_was_shown():
    box = Toolbox(MANAN, "client", HERO)
    record = graph.sources("manan", HERO)[0]["s"]
    sentence = next(s for s in sentences(record["text"]) if len(s) > 20)
    box.call("list_records", {})  # titles only so far
    assert box.conclude({"quotes": [{"record_id": record["id"], "quote": sentence}]})["quotes"] == []
    box.call("read_record", {"id": record["id"]})
    assert box.conclude({"quotes": [{"record_id": record["id"], "quote": sentence}]})["quotes"]


def test_a_lead_draft_needs_the_lead_to_be_claimed(monkeypatch):
    box = Toolbox(MANAN, "prospect", "alpha")
    shown = box.call("get_lead", {})
    assert "Alpha Test Bank" in shown and "Not claimed" in shown
    oid = next(iter(box.offerings))
    assert "claimed" in box.call("save_draft", {"offering_id": oid})
    assert not graph.drafts("manan")
    assert graph.claim("manan", "alpha")
    box = Toolbox(MANAN, "prospect", "alpha")
    box.call("get_lead", {})
    assert "Draft saved" in box.call("save_draft", {"offering_id": oid})


def test_without_a_model_the_button_is_hidden_and_the_route_says_why(monkeypatch):
    monkeypatch.setattr(llm, "configured", lambda: False)
    manan = sign_in("manan")
    assert "Investigate with agent" not in manan.get(f"/accounts/{HERO}").text
    reply = manan.post(f"/accounts/{HERO}/investigate")
    assert reply.status_code == 200 and "needs the AI model" in reply.text


def test_the_page_shows_the_agent_trace(monkeypatch):
    script(monkeypatch, {"action": "get_renewal", "reason": "check timing"}, {"action": "finish", "args": {"summary": "Renewal is close.", "offering_id": None}})
    manan = sign_in("manan")
    assert "Investigate with agent" in manan.get(f"/accounts/{HERO}").text
    reply = manan.post(f"/accounts/{HERO}/investigate")
    assert reply.status_code == 200 and "Renewal is close." in reply.text and "How the agent got here" in reply.text
    assert "Renewal is close." in manan.get(f"/accounts/{HERO}").text  # still there after a reload
