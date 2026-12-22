"""Web app. Every route except login needs a signed-in user; every client read is checked again in the graph."""
from datetime import date, datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import quote

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import agent, auth, deals, graph, llm, opportunities, prospects
from ..guardrails import Blocked
from ..market import scan

HERE = Path(__file__).parent
app = FastAPI(title="DealMate", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")
KIND_NAMES = {"ticket": ("ticket", "tickets"), "status": ("status report", "status reports"),
              "note": ("meeting note", "meeting notes"), "news": ("news item", "news items")}


def money(value: float) -> str:
    return f"${value / 1e6:.2f}M" if value >= 1e6 else f"${value / 1e3:.0f}K"


def nice_date(value: str | None) -> str:
    return datetime.fromisoformat(value).strftime("%d %b %Y").lstrip("0") if value else "Not set"


def nice_time(value: str) -> str:
    return datetime.fromisoformat(value).strftime("%d %b %Y, %H:%M").lstrip("0")


def counts_text(counts: dict) -> str:
    parts = [f"{n} {KIND_NAMES[k][n != 1]}" for k, n in counts.items()]
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"


def evidence_path(nodes: list[dict], pain: str, offering: str, case: dict | None) -> dict:
    """Positions for the four-column picture. Extra sources are folded into one node."""
    shown = nodes[:5]
    left = [{"label": n["label"], "sub": n["sub"], "href": n["href"]} for n in shown]
    if len(nodes) > 5:
        left.append({"label": f"+ {len(nodes) - 5} more", "sub": "records with the same problem", "href": "#evidence"})
    step, height = 58, max(len(left) * 58 + 20, 200)
    top = (height - len(left) * step) / 2
    for i, n in enumerate(left):
        n["y"] = top + i * step + 5
    return {"left": left, "height": height, "mid": height / 2, "pain": pain, "offering": offering, "case": case and case["title"],
            "case_note": case and ("Published by Incedo" if case["url"] else "Recent win" if case["id"].startswith("won-") else "Illustrative example")}


templates.env.filters.update(money=money, nice_date=nice_date, nice_time=nice_time, counts=counts_text, q=lambda s: quote(s or "", safe=""))


class NotSignedIn(Exception):
    pass


def user_of(request: Request) -> dict:
    user = auth.current(request.cookies.get(auth.COOKIE))
    if not user:
        raise NotSignedIn
    return user


User = Annotated[dict, Depends(user_of)]
Text = Annotated[str, Form()]


def page(request: Request, name: str, user: dict | None = None, status: int = 200, **ctx) -> HTMLResponse:
    ctx |= {"user": user, "llm_on": llm.configured(), "agent_on": agent.available(), "offline": graph.is_down(), "today": date.today(),
            "notice": request.query_params.get("notice") if request.query_params.get("notice") in NOTICES else None, "notices": NOTICES}
    return templates.TemplateResponse(request, name, ctx, status_code=status)


NOTICES = {"approved": "Approved and added to your deals. Nothing has been sent.", "saved": "Draft saved.", "rejected": "Draft rejected.",
           "moved": "Deal updated.", "won": "Deal won. It is now an anonymised case study, and leads have been re-ranked.",
           "claimed": "This lead is yours. You can prepare a message now.", "taken": "Someone else has already claimed this lead."}


def back(url: str, notice: str | None = None) -> RedirectResponse:
    return RedirectResponse(f"{url}?notice={notice}" if notice else url, 303)


def missing() -> HTTPException:
    """The same answer for 'does not exist' and 'not yours', so nothing leaks."""
    return HTTPException(404)


@app.middleware("http")
async def headers(request: Request, call_next):
    reply: Response = await call_next(request)
    reply.headers.update({"X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin",
                          "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"})
    if not request.url.path.startswith("/static"):
        reply.headers["Cache-Control"] = "no-store"  # Back must not show the last user's pages after logout
    return reply


@app.exception_handler(NotSignedIn)
def to_login(request: Request, _):
    return RedirectResponse("/login", 303)


@app.exception_handler(404)
def not_found(request: Request, _):
    return page(request, "message.html", auth.current(request.cookies.get(auth.COOKIE)), 404, title="Not available",
                text="This page does not exist, or it belongs to an account you are not assigned to.")


@app.exception_handler(graph.GraphDown)
def graph_down(request: Request, _):
    text = ("Changes need the database, which cannot be opened. Saved pages still open." if request.method == "POST"
            else "The database cannot be opened and this page has no saved copy. Run scripts/load_graph.py with the app stopped.")
    return page(request, "message.html", auth.current(request.cookies.get(auth.COOKIE)), 503, title="Database offline", text=text)


@app.get("/login")
def login_form(request: Request):
    return page(request, "login.html")


@app.post("/login")
def login(request: Request, username: Text, password: Text):
    token = auth.login(username, password)
    if not token:
        return page(request, "login.html", status=401, error="That user name or password is not right.")
    reply = back("/")
    reply.set_cookie(auth.COOKIE, token, max_age=auth.MAX_AGE, httponly=True, samesite="lax", secure=request.url.scheme == "https")
    return reply


@app.post("/logout")
def logout():
    reply = back("/login")
    reply.delete_cookie(auth.COOKIE)
    return reply


@app.get("/")
def home(request: Request, user: User):
    uid = user["id"]
    opps, my_deals = opportunities.for_user(uid), graph.deals(uid)
    renewals = [{**a, "days": (date.fromisoformat(a["sow_end"]) - date.today()).days} for a in graph.accounts(uid) if a["sow_end"]]
    open_deals = [d for d in my_deals if d["deal"]["stage"] not in ("Won", "Lost")]
    return page(request, "home.html", user, best=opps[0] if opps else None, opps=opps[1:5], open_deals=open_deals,
                pipeline=sum(d["deal"]["value"] for d in open_deals),
                stages=[(s, sum(d["deal"]["stage"] == s for d in my_deals)) for s in deals.STAGES],
                renewals=[r for r in renewals if 0 <= r["days"] <= 120], leads=prospects.for_user(uid)[:4],
                waiting=[d for d in graph.drafts(uid) if d["d"]["status"] == "draft"])


@app.get("/accounts")
def accounts(request: Request, user: User):
    rows = [{**a, "opps": opportunities.ranked(user["id"], a["id"])} for a in graph.accounts(user["id"])]
    return page(request, "accounts.html", user, rows=rows)


@app.get("/accounts/{cid}")
def account(request: Request, user: User, cid: str):
    uid = user["id"]
    acc = graph.account(uid, cid)
    if not acc:
        raise missing()
    return page(request, "account.html", user, a=acc, opps=opportunities.ranked(uid, cid), space=graph.whitespace(uid, cid),
                sources=graph.sources(uid, cid), activity=graph.activity(uid, cid),
                deals=[d for d in graph.deals(uid) if d["target_id"] == cid], run=agent.last_run(uid, "client", cid))


def investigate(request: Request, user: dict, kind: str, target: str):
    """The optional research agent. Not found and not allowed give the same 404 as everywhere else."""
    try:
        result = agent.run(user, kind, target)
    except agent.NotFound:
        raise missing()
    return page(request, "_agent.html", user, run=result)


@app.post("/accounts/{cid}/investigate")
def investigate_account(request: Request, user: User, cid: str):
    return investigate(request, user, "client", cid)


@app.post("/leads/{pid}/investigate")
def investigate_lead(request: Request, user: User, pid: str):
    return investigate(request, user, "prospect", pid)


def my_draft(uid: str, kind: str, target: str, offering: str) -> dict | None:
    return next((d["d"] for d in graph.drafts(uid) if d["d"]["id"] == f"{uid}:{kind}:{target}:{offering}"), None)


def opportunity_page(request, user, cid, oid, status=200, **extra):
    acc = graph.account(user["id"], cid)
    opp = next((o for o in opportunities.ranked(user["id"], cid) if o["offering"]["id"] == oid), None) if acc else None
    if not opp:
        raise missing()
    nodes = [{"label": e["id"], "sub": e["title"], "href": f"#src-{e['id']}"} for e in opp["evidence"]]
    return page(request, "opportunity.html", user, status, a=acc, o=opp, draft=my_draft(user["id"], "client", cid, oid), kind="client",
                target=cid, path=evidence_path(nodes, opp["pain"], opp["offering"]["name"], opp["case"]), **extra)


@app.get("/accounts/{cid}/opportunities/{oid}")
def opportunity(request: Request, user: User, cid: str, oid: str):
    return opportunity_page(request, user, cid, oid)


@app.get("/leads")
def leads(request: Request, user: User):
    return page(request, "leads.html", user, leads=prospects.for_user(user["id"]), scan=graph.last_scan(user["id"]))


@app.post("/leads/scan")
def scan_now(request: Request, user: User):
    error = None
    try:
        scan.run_live()
    except scan.ScanFailed as exc:
        error = str(exc)
    return page(request, "_leads.html", user, leads=prospects.for_user(user["id"]), scan=graph.last_scan(user["id"]), error=error)


def lead_page(request, user, pid, status=200, **extra):
    lead = next((p for p in prospects.for_user(user["id"]) if p["id"] == pid), None)
    if not lead:
        raise missing()
    best = lead["best"]
    mine = (lead["claimed"] or {}).get("id") == user["id"]
    nodes = [{"label": s["type"].capitalize(), "sub": s["title"], "href": f"#sig-{i}"} for i, s in enumerate(best["signals"], 1)]
    return page(request, "lead.html", user, status, p=lead, m=best, mine=mine, kind="prospect", target=pid,
                draft=my_draft(user["id"], "prospect", pid, best["offering"]["id"]) if mine else None,
                path=evidence_path(nodes, best["pain"], best["offering"]["name"], best["case"]), run=agent.last_run(user["id"], "prospect", pid), **extra)


@app.get("/leads/{pid}")
def lead(request: Request, user: User, pid: str):
    return lead_page(request, user, pid)


@app.post("/leads/{pid}/claim")
def claim(user: User, pid: str):
    return back(f"/leads/{pid}", "claimed" if graph.claim(user["id"], pid) else "taken")


def draft_url(kind: str, target: str, offering: str) -> str:
    return f"/accounts/{target}/opportunities/{offering}" if kind == "client" else f"/leads/{target}"


@app.post("/drafts/{kind}/{target}/{offering}/prepare")
def prepare(user: User, kind: str, target: str, offering: str):
    if kind not in ("client", "prospect") or not deals.prepare(user, kind, target, offering):
        raise missing()
    return RedirectResponse(draft_url(kind, target, offering) + "#message", 303)


@app.post("/drafts/{kind}/{target}/{offering}")
def decide(request: Request, user: User, kind: str, target: str, offering: str, action: Text, subject: Text = "", body: Text = ""):
    if kind not in ("client", "prospect"):
        raise missing()
    try:
        if not deals.decide(user, kind, target, offering, action, subject, body):
            raise missing()
    except Blocked as exc:
        extra = {"error": str(exc), "typed": {"subject": subject, "body": body}}
        if kind == "client":
            return opportunity_page(request, user, target, offering, 422, **extra)
        return lead_page(request, user, target, 422, **extra)
    return back(draft_url(kind, target, offering), {"approve": "approved", "save": "saved", "reject": "rejected"}[action])


@app.get("/deals")
def deal_board(request: Request, user: User):
    rows = graph.deals(user["id"])
    return page(request, "deals.html", user, stages=deals.STAGES, columns={s: [d for d in rows if d["deal"]["stage"] == s] for s in deals.STAGES})


@app.post("/deals/{did}")
def move_deal(user: User, did: str, stage: Text, next_step: Text = ""):
    if not deals.move(user, did, stage, next_step):
        raise missing()
    return back("/deals", "won" if stage == "Won" else "moved")


@app.get("/drafts")
def draft_list(request: Request, user: User):
    rows = [{**d, "url": draft_url(d["d"]["kind"], d["target_id"], d["d"]["offering"])} for d in graph.drafts(user["id"])]
    return page(request, "drafts.html", user, rows=rows)
