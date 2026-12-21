"""Drafts, approvals and deal stages. Nothing is ever sent from here."""
from datetime import date, datetime

from pydantic import BaseModel

from . import graph, llm, opportunities, prospects
from .guardrails import Blocked, check_no_other_client

STAGES = ["New", "Contacted", "Meeting", "Proposal", "Won", "Lost"]
DONE = {"save": "Edited", "approve": "Approved", "reject": "Rejected"}


class Message(BaseModel):
    talking_points: list[str]
    subject: str
    body: str


PROMPT = """You help an Incedo account manager prepare a short, polite business email.
Use only the facts given. Do not invent numbers, results, names or promises. Do not mention scores, internal ticket IDs or the
phrase "pain point". If case_study is given, refer to it only in its anonymised form. Address contact_name if given,
otherwise write "Hello,". Pick the two strongest facts from evidence and say them plainly; do not list every record or figure.
For a new contact, refer to the public news lightly and do not claim to know their internal problems.
Body: 90 to 140 words, plain text, ending with "Kind regards," and the sender's name. Also give three short talking points."""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def find(uid: str, kind: str, target: str, offering: str) -> dict | None:
    """The facts behind one draft, or None if the user has no access to them."""
    if kind == "client":
        acc = graph.account(uid, target)
        opp = next((o for o in opportunities.ranked(uid, target) if o["offering"]["id"] == offering), None) if acc else None
        return opp and {"name": acc["name"], "offering": opp["offering"], "pain": opp["pain"], "case": opp["case"],
                        "contact": opp["contact"], "quotes": [e["quote"] for e in opp["evidence"][:6]],
                        "count": len(opp["evidence"]), "sow_days": opp["sow_days"]}
    lead = next((p for p in prospects.for_user(uid) if p["id"] == target), None)
    if not lead or (lead["claimed"] or {}).get("id") != uid:
        return None
    match = next((m for m in lead["matches"] if m["offering"]["id"] == offering), None)
    return match and {"name": lead["name"], "offering": match["offering"], "pain": match["pain"],
                      # A real company is only told about case studies Incedo has published.
                      "case": match["case"] if match["case"] and match["case"]["url"] else None,
                      "contact": lead["contacts"][0] if lead["contacts"] else None,
                      "quotes": [s["quote"] for s in match["signals"][:3]], "count": len(match["signals"]), "sow_days": None}


def template(facts: dict, kind: str, sender: str) -> Message:
    offer, pain, n = facts["offering"], facts["pain"].lower(), facts["count"]
    hello = f"Hello {facts['contact']['name'].split()[0]}," if facts["contact"] else "Hello,"
    if kind == "client":
        seen = f"While supporting your teams, we have noticed a repeated theme: {pain}. It has come up in {n} recent records."
        support = f"{facts['pain']}: shown by {n} record{'s' if n != 1 else ''}."
    else:
        seen = f"I read the recent public news about {facts['name']}, and one theme stood out: {pain}."
        support = f"{facts['pain']}: shown by {n} public signal{'s' if n != 1 else ''}."
    service = offer["name"] if offer["name"].startswith("Incedo") else f"Incedo's {offer['name']}"
    case = " We have an anonymised example from a similar organisation that I can share." if facts["case"] else ""
    body = (f"{hello}\n\n{seen}\n\n{service} may help. {offer['summary']}{case}\n\n"
            "Would you have 30 minutes in the next two weeks to talk it through? "
            f"If this is not a priority now, I would still value your view.\n\nKind regards,\n{sender}")
    days = facts["sow_days"]
    last = (f"The current SOW ends in {days} days, so raise this before renewal talks." if days and days > 0
            else "Ask how they handle this today and who owns it.")
    return Message(talking_points=[support, f"{offer['name']}: {offer['summary']}", last],
                   subject=f"{offer['name']}: an idea for {facts['name']}", body=body)


def prepare(user: dict, kind: str, target: str, offering: str) -> bool:
    facts = find(user["id"], kind, target, offering)
    if not facts:
        return False
    names = graph.other_client_names(target if kind == "client" else None)
    contact, case = facts["contact"], facts["case"]
    try:
        msg = llm.ask(PROMPT, {
            "sender": user["name"], "recipient_company": facts["name"],
            "relationship": "existing client" if kind == "client" else "new contact",
            "contact_name": contact and contact["name"], "contact_role": contact and contact["role"], "theme": facts["pain"],
            "evidence": facts["quotes"], "offering": facts["offering"]["name"], "offering_summary": facts["offering"]["summary"],
            "case_study": case and {"title": case["title"], "summary": case["summary"]}}, Message)
        check_no_other_client("\n".join([msg.subject, msg.body, *msg.talking_points]), names)
        method = "llm"
    except (llm.LLMUnavailable, Blocked):
        msg, method = template(facts, kind, user["name"]), "template"
    saved = graph.save_draft(user["id"], kind, target, offering, {
        "subject": msg.subject, "body": msg.body, "points": msg.talking_points, "status": "draft", "method": method,
        "updated": now(), "recipient": (contact or {}).get("email", "")})
    if saved:
        graph.log_activity(user["id"], target, f"Prepared a draft for {facts['offering']['name']}", now())
    return saved


def decide(user: dict, kind: str, target: str, offering: str, action: str, subject: str, body: str) -> bool:
    """action: save, approve or reject. Approving creates the deal. Raises Blocked if the text names another client."""
    uid = user["id"]
    draft = next((d for d in graph.drafts(uid) if d["d"]["id"] == f"{uid}:{kind}:{target}:{offering}"), None)
    if not draft or action not in DONE:
        return False
    fields = {"status": {"save": "draft", "approve": "approved", "reject": "rejected"}[action], "updated": now()}
    if action != "reject":
        check_no_other_client(f"{subject}\n{body}", graph.other_client_names(target if kind == "client" else None))
        fields |= {"subject": subject.strip(), "body": body.strip()}
    if not graph.save_draft(uid, kind, target, offering, fields):
        return False
    if action == "approve":
        graph.create_deal(uid, kind, target, offering, str(date.today()))
    graph.log_activity(uid, target, f"{DONE[action]} the message \"{draft['d']['subject'][:80]}\"", now())
    return True


def move(user: dict, deal_id: str, stage: str, next_step: str) -> dict | None:
    if stage not in STAGES:
        return None
    done = graph.set_stage(user["id"], deal_id, stage, next_step.strip()[:120], str(date.today()))
    if done:
        graph.log_activity(user["id"], done["target_id"], f"Moved {done['offering']} to {stage}", now())
    return done
