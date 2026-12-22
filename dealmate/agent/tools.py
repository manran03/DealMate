"""The research agent's tools.

Each tool wraps a function that already checks what the user may see, and the user id is fixed here, never chosen by the model.
There is deliberately no tool to approve, send, claim, move a deal or change a stage: the agent can read, save one draft and write a note.
The toolbox remembers every record the agent has been shown, so its final quotes can be checked against exactly that text.
"""
import json
from datetime import date

import httpx

from .. import config, deals, graph, opportunities, prospects, scoring
from ..extract import sentences
from ..guardrails import Blocked, check_no_other_client, quote_in_text
from ..market import edgar, gnews

CLIP = 1500


class NotFound(Exception):
    """Missing and not allowed look the same."""


def clip(text: str, n: int = CLIP) -> str:
    return text if len(text) <= n else text[:n].rsplit(" ", 1)[0] + " ..."


class Toolbox:
    def __init__(self, user: dict, kind: str, target: str):
        self.user, self.kind, self.target, self.uid = user, kind, target, user["id"]
        self.seen: dict[str, str] = {}      # record id -> the text the agent was shown
        self.titles: dict[str, str] = {}
        self.urls: dict[str, str] = {}
        self.offerings: dict[str, str] = {}  # offering ids the agent has been shown
        self.drafts: list[str] = []
        self._counts: dict[str, int] = {}
        if kind == "client":
            found = graph.account(self.uid, target)
            self.tools = {
                "list_opportunities": ("ranked offerings this client has not bought, each with the records that show the problem. args: none", self.list_opportunities),
                "list_records": ("the client's tickets, reports, notes and news, newest first. args: kind (ticket|status|note|news, optional), limit (optional)", self.list_records),
                "search_records": ("find sentences in the client's records. args: query", self.search_records),
                "read_record": ("read one record in full. args: id", self.read_record),
                "get_stakeholders": ("the client's contacts and roles. args: none", self.get_stakeholders),
                "get_renewal": ("when the current SOW ends. args: none", self.get_renewal),
                "get_whitespace": ("every offering and whether the client bought it. args: none", self.get_whitespace),
                "check_peers": ("how many similar clients bought an offering. args: offering_id", self.check_peers),
                "find_cases": ("anonymised case studies for an offering. args: offering_id", self.find_cases),
                "save_draft": ("write an email draft for one offering, for the account manager to edit and approve. args: offering_id", self.save_draft),
                "log_note": ("add a short note to the account's activity. args: text", self.log_note),
            }
        else:
            found = self._lead()
            self.tools = {
                "get_lead": ("the lead's signals, matching offerings, named contacts and whether it is claimed. args: none", self.get_lead),
                "fetch_news": ("look for recent news headlines about this company. args: none", self.fetch_news),
                "fetch_filings": ("look for this company's recent SEC filings. args: none", self.fetch_filings),
                "save_draft": ("write an email draft for one offering. Only works for a lead the user has claimed. args: offering_id", self.save_draft),
                "log_note": ("add a short note to the lead's activity. args: text", self.log_note),
            }
        if not found:
            raise NotFound
        self.name = found["name"]

    # ---------- plumbing ----------

    def descriptions(self) -> dict[str, str]:
        return {name: text for name, (text, _) in self.tools.items()}

    def call(self, action: str, args: dict) -> str:
        if action not in self.tools:
            return f"error: unknown action. Choose one of: {', '.join(self.tools)}, finish."
        try:
            return self.tools[action][1](args if isinstance(args, dict) else {})
        except Blocked as exc:
            return str(exc)
        except (httpx.HTTPError, KeyError, ValueError, TypeError, OSError) as exc:
            return f"error: that action failed ({type(exc).__name__})."

    def _show(self, rid: str, title: str, text: str) -> None:
        self.titles[rid] = title
        if text not in self.seen.get(rid, ""):
            self.seen[rid] = f"{self.seen.get(rid, '')}\n{text}".strip()

    def _id(self, prefix: str) -> str:
        self._counts[prefix] = self._counts.get(prefix, 0) + 1
        return f"{prefix}{self._counts[prefix]}"

    def _other_names(self) -> list[str]:
        return graph.other_client_names(self.target if self.kind == "client" else None)

    @staticmethod
    def _arg(args: dict, key: str) -> str:
        return str(args.get(key) or "").strip()

    # ---------- existing client ----------

    def _records(self) -> list[dict]:
        return [r["s"] for r in graph.sources(self.uid, self.target)]

    def list_opportunities(self, args: dict) -> str:
        found = opportunities.ranked(self.uid, self.target)[:6]
        if not found:
            return "No evidence-backed opportunities for this client."
        lines = []
        for o in found:
            self.offerings[o["offering"]["id"]] = o["offering"]["name"]
            case = o["case"]["title"] if o["case"] else "none"
            who = o["contact"]["name"] if o["contact"] else "none named"
            lines.append(f"{o['offering']['id']} | {o['offering']['name']} | problem: {o['pain']} | score {o['score']} | "
                         f"{len(o['evidence'])} records | case study: {case} | problem owner: {who}")
            for e in o["evidence"][:3]:
                self._show(e["id"], e["title"], e["quote"])
                lines.append(f'    {e["id"]} ({e["kind"]}, {e["date"][:10]}): "{e["quote"]}"')
        return "\n".join(lines)

    def list_records(self, args: dict) -> str:
        rows = self._records()
        if kind := self._arg(args, "kind"):
            rows = [r for r in rows if r["kind"] == kind]
        shown = rows[:max(1, min(int(args.get("limit") or 15), 30))]
        lines = []
        for r in shown:
            self._show(r["id"], r["title"], r["title"])
            lines.append(f"{r['id']} | {r['kind']} | {r['date'][:10]} | {r['title']} | tagged: {', '.join(r['pains']) or 'none'}")
        return f"{len(rows)} records, newest first. Showing {len(shown)}.\n" + "\n".join(lines)

    def search_records(self, args: dict) -> str:
        query = self._arg(args, "query").lower()
        if len(query) < 3:
            return "error: give a query of at least 3 characters."
        lines = []
        for r in self._records():
            hit = next((s for s in sentences(f"{r['title']}\n{r['text']}") if query in s.lower()), None)
            if hit:
                hit = clip(hit, 300)
                self._show(r["id"], r["title"], hit)
                lines.append(f"{r['id']} | {r['date'][:10]} | {hit}")
            if len(lines) == 8:
                break
        return "\n".join(lines) or "No record contains that."

    def read_record(self, args: dict) -> str:
        rid = self._arg(args, "id")
        r = next((r for r in self._records() if r["id"] == rid), None)
        if not r:
            return "error: no such record. Use an id from list_records, search_records or list_opportunities."
        body = clip(r["text"])
        self._show(rid, r["title"], f"{r['title']}\n{body}")
        return f"{rid} ({r['kind']}, {r['date'][:10]}) {r['title']}\n{body}"

    def get_stakeholders(self, args: dict) -> str:
        people = graph.account(self.uid, self.target)["people"]
        return "\n".join(f"{p['name']}, {p['role']}" for p in people) or "No contacts recorded."

    def get_renewal(self, args: dict) -> str:
        end = graph.account(self.uid, self.target)["sow_end"]
        if not end:
            return "No SOW end date is recorded."
        days = (date.fromisoformat(end[:10]) - date.today()).days
        return f"The SOW ends on {end[:10]}, in {days} days." if days >= 0 else f"The SOW ended on {end[:10]}."

    def get_whitespace(self, args: dict) -> str:
        rows = graph.whitespace(self.uid, self.target)
        for r in rows:
            self.offerings[r["id"]] = r["name"]
        return "\n".join(f"{r['id']} | {r['name']} | {'bought' if r['bought'] else 'not bought'} | {clip(r['summary'], 110)}" for r in rows)

    def _gap(self, args: dict) -> dict | None:
        oid = self._arg(args, "offering_id")
        return next((g for g in graph.gaps(self.uid, self.target) if g["offering"]["id"] == oid), None)

    def check_peers(self, args: dict) -> str:
        gap = self._gap(args)
        if not gap:
            return "No evidence-backed gap for that offering at this client."
        if gap["peers"] < scoring.MIN_PEERS or gap["peers_bought"] < scoring.MIN_PEERS:
            return "Too few similar clients to say anything. Do not claim that similar clients bought it."
        return f"{gap['peers_bought']} of {gap['peers']} similar clients in this industry have bought it."

    def find_cases(self, args: dict) -> str:
        gap = self._gap(args)
        cases = gap["cases"] if gap else []
        return "\n".join(f"{c['id']} | {c['title']} | {c['industry']} | {'published by Incedo' if c['url'] else 'illustrative'} | {clip(c['summary'], 200)}"
                         for c in cases) or "No case study for this offering."

    # ---------- new lead ----------

    def _lead(self) -> dict | None:
        return next((p for p in prospects.for_user(self.uid) if p["id"] == self.target), None)

    def get_lead(self, args: dict) -> str:
        lead = self._lead()
        owner = lead["claimed"]
        lines = [f"{lead['name']}. " + ("Claimed by you." if owner and owner["id"] == self.uid else
                                         f"Claimed by {owner['name']}." if owner else "Not claimed yet.")]
        for m in lead["matches"][:3]:
            self.offerings[m["offering"]["id"]] = m["offering"]["name"]
            lines.append(f"{m['offering']['id']} | {m['offering']['name']} | problem: {m['pain']} | score {m['score']} | buyer: {m['offering']['buyer_role']}")
            for s in m["signals"][:3]:
                sid = self._id("S")
                self._show(sid, s["title"], f"{s['title']}\n{s['quote']}")
                self.urls[sid] = s["url"]
                lines.append(f'    {sid} ({s["type"]}, {s["source"]}, {s["date"][:10]}): "{s["quote"]}"')
        for k in lead["contacts"][:3]:
            cid = self._id("C")
            self._show(cid, k["name"], k["quote"])
            self.urls[cid] = k["url"]
            lines.append(f'Named contact {cid}: {k["name"]}, {k["role"]}: "{k["quote"]}"')
        if not lead["contacts"]:
            lines.append("No person is named in the public sources so far.")
        return "\n".join(lines)

    def fetch_news(self, args: dict) -> str:
        items = sorted(gnews.fetch([{"id": self.target, "name": self.name, "aliases": [self.name]}]), key=lambda i: i["date"], reverse=True)[:8]
        lines = []
        for i in items:
            nid = self._id("N")
            self._show(nid, i["title"], i["title"])
            self.urls[nid] = i["url"]
            lines.append(f"{nid} | {i['date']} | {i['title']}")
        return "\n".join(lines) or "No recent headlines found."

    def fetch_filings(self, args: dict) -> str:
        if edgar.skip_reason():
            return "SEC access is not configured, so filings cannot be fetched."
        watchlist = json.loads((config.DATA / "prospects" / "watchlist.json").read_text("utf-8"))
        w = next((w for w in watchlist if w["name"] == self.name), None)
        if not w:
            return "This company is not on the filing watchlist, so no filing source is available."
        lines = []
        for f in edgar.filings_for(w)[:3]:
            fid, body = self._id("F"), clip(f["text"], 900)
            self._show(fid, f["title"], f"{f['title']}\n{body}")
            self.urls[fid] = f["url"]
            lines.append(f"{fid} | {f['date']} | {f['title']}\n{body}")
        return "\n".join(lines) or "No recent filings of interest."

    # ---------- both ----------

    def save_draft(self, args: dict) -> str:
        oid = self._arg(args, "offering_id")
        if oid not in self.offerings:
            return "error: use an offering id that a tool result has shown you."
        key = f"{self.uid}:{self.kind}:{self.target}:{oid}"
        existing = next((d["d"] for d in graph.drafts(self.uid) if d["d"]["id"] == key), None)
        if existing:  # a person may have edited or approved it
            return f"A draft for this offering already exists (status {existing['status']}). The agent never overwrites it."
        if not deals.prepare(self.user, self.kind, self.target, oid):
            return ("Could not prepare a draft: there is no evidence-backed opportunity with that offering id." if self.kind == "client" else
                    "Could not prepare a draft: the lead must be claimed by this user first, and the offering must match one of its signals. "
                    "The agent cannot claim leads.")
        self.drafts.append(self.offerings[oid])
        return "Draft saved for the account manager to review. Nothing has been sent."

    def log_note(self, args: dict) -> str:
        text = clip(self._arg(args, "text"), 200)
        if not text:
            return "error: give the note text."
        check_no_other_client(text, self._other_names())
        graph.log_activity(self.uid, self.target, f"Agent: {text}", deals.now())
        return "Noted."

    # ---------- the conclusion ----------

    def conclude(self, args: dict) -> dict:
        """Keeps only what code can verify: quotes that are in records the agent saw, and an offering it was shown."""
        names = self._other_names()
        summary, step = str(args.get("summary") or "").strip()[:1200], str(args.get("next_step") or "").strip()[:300]
        try:
            check_no_other_client(f"{summary}\n{step}", names)
        except Blocked:
            summary, step = "The agent's summary was withheld because it named another client.", ""
        quotes, dropped, used = [], 0, set()
        for q in args.get("quotes") or []:
            rid, text = (str(q.get("record_id") or ""), str(q.get("quote") or "")) if isinstance(q, dict) else ("", "")
            if rid in self.seen and quote_in_text(text, self.seen[rid]) and not self._leak(text, names) and text not in used:
                used.add(text)
                quotes.append({"record_id": rid, "title": self.titles.get(rid, ""), "quote": text.strip(), "url": self.urls.get(rid)})
            else:
                dropped += 1
        oid = str(args.get("offering_id") or "")
        return {"summary": summary or "The agent gave no summary.", "next_step": step, "quotes": quotes, "dropped": dropped,
                "offering": {"id": oid, "name": self.offerings[oid]} if oid in self.offerings else None}

    @staticmethod
    def _leak(text: str, names: list[str]) -> bool:
        try:
            check_no_other_client(text, names)
        except Blocked:
            return True
        return False
