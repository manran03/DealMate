"""The graph, stored in a local LadybugDB file, and all Cypher.

Every query about a client takes a user id and goes through CAN_ACCESS.
Reads marked @saved keep their last result per user, so the demo can be shown read-only if the database cannot be opened.
Only one process can have the database open, so stop the app before running scripts/load_graph.py.
"""
import functools
import hashlib
import json
import logging
import os
import threading
import time
import uuid
from contextlib import contextmanager

import ladybug

from . import config

log = logging.getLogger(__name__)
_lock = threading.RLock()  # one connection, used by one request at a time
_db = _conn = None
_down_until = 0.0

NODES = {
    "Industry": "name", "PainPoint": "id, name", "Offering": "id, name, kind, summary, buyer_role, url, value INT64",
    "CaseStudy": "id, title, summary, industry, url, deal_id", "Client": "id, name, health", "SOW": "id, end_date", "Engagement": "id, name",
    "Source": "id, kind, title, text, date", "Stakeholder": "id, name, role, email", "User": "id, name, role",
    "Deal": "id, stage, next_step, updated, value INT64",
    "Draft": "id, kind, offering, subject, body, status, method, updated, recipient, points STRING[]",
    "Activity": "id, text, at", "Prospect": "id, name", "Contact": "id, name, role, url, quote", "Scan": "id, at, sources, live BOOL",
}
LINKS = {
    "IN_INDUSTRY": "FROM Client TO Industry, FROM Prospect TO Industry", "BOUGHT": "FROM Client TO Offering, FROM Prospect TO Offering, deal_id STRING",
    "HAS_SOW": "FROM Client TO SOW", "UNDER": "FROM Engagement TO SOW", "HAS_SOURCE": "FROM Client TO Source",
    "SHOWS": "FROM Source TO PainPoint, FROM Prospect TO PainPoint, quote STRING, method STRING, url STRING, date STRING, "
             "type STRING, title STRING, source STRING",
    "SOLVES": "FROM Offering TO PainPoint", "PROVES": "FROM CaseStudy TO Offering", "ADDRESSES": "FROM CaseStudy TO PainPoint",
    "WORKS_AT": "FROM Stakeholder TO Client", "OWNS": "FROM Stakeholder TO PainPoint", "CAN_ACCESS": "FROM User TO Client",
    "CLAIMED": "FROM User TO Prospect", "OWNS_DEAL": "FROM User TO Deal", "DEAL_WITH": "FROM Deal TO Client, FROM Deal TO Prospect",
    "DEAL_FOR": "FROM Deal TO Offering", "WROTE": "FROM User TO Draft", "DONE_BY": "FROM Activity TO User",
    "ABOUT": "FROM Draft TO Client, FROM Draft TO Prospect, FROM Activity TO Client, FROM Activity TO Prospect",
    "CONTACT_AT": "FROM Contact TO Prospect",
}


class GraphDown(Exception):
    pass


def is_down() -> bool:
    return time.monotonic() < _down_until


def _open(create: bool = False) -> None:
    global _db, _conn, _down_until
    if is_down():
        raise GraphDown
    if _conn:
        return
    if not create and not config.DB_PATH.exists():
        raise GraphDown("not loaded yet")
    try:
        config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        _db = ladybug.Database(str(config.DB_PATH), buffer_pool_size=256 * 1024 * 1024)
        _conn = ladybug.Connection(_db)
    except RuntimeError as exc:  # usually: another process has it open
        log.warning("Cannot open the database: %s", exc)
        _db = _conn = None
        _down_until = time.monotonic() + 10
        raise GraphDown from exc


def run(query: str, **params) -> list[dict]:
    with _lock:
        _open()
        result = _conn.execute(query, params)
        try:
            names = result.get_column_names()
            rows = []
            while result.has_next():
                rows.append(dict(zip(names, result.get_next())))
            return rows
        finally:
            result.close()


def _lists(rows: list[dict], key: str) -> list[dict]:
    """LadybugDB returns null, not an empty list, when collect() finds nothing."""
    return [{**r, key: r[key] or []} for r in rows]


@contextmanager
def transaction():
    """All or nothing."""
    with _lock:
        run("BEGIN TRANSACTION")
        try:
            yield
        except BaseException:
            run("ROLLBACK")
            raise
        run("COMMIT")


def saved(fn):
    @functools.wraps(fn)
    def wrapper(*args):
        key = hashlib.sha256(json.dumps([fn.__name__, *args]).encode()).hexdigest()[:32]
        path = config.VAR / "saved" / f"{fn.__name__}-{key}.json"
        try:
            with _lock:
                result = fn(*args)
        except GraphDown:
            if path.exists():
                return json.loads(path.read_text("utf-8"))
            raise
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False), "utf-8")
        return result
    return wrapper


ACCESS = "MATCH (u:User {id: $uid})-[:CAN_ACCESS]->(c:Client {id: $cid}) "


def _label(kind: str) -> tuple[str, str]:
    """(node label, link that gives a user the right to act on it)"""
    return ("Client", "CAN_ACCESS") if kind == "client" else ("Prospect", "CLAIMED")


def _node(label: str, **fields) -> None:
    run(f"CREATE (:{label} {{{', '.join(f'{k}: ${k}' for k in fields)}}})", **fields)


def _link(a: str, a_id: str, link: str, b: str, b_id: str, **fields) -> None:
    key = "name" if b == "Industry" else "id"
    props = f" {{{', '.join(f'{k}: ${k}' for k in fields)}}}" if fields else ""
    run(f"MATCH (a:{a} {{id: $a_id}}), (b:{b} {{{key}: $b_id}}) CREATE (a)-[:{link}{props}]->(b)", a_id=a_id, b_id=b_id, **fields)


# ---------- loading ----------

def load_all(cat: dict, data: dict, tags: list[dict]) -> None:
    """Builds a new database file, then swaps it in. The old data stays if anything fails."""
    path, new = config.DB_PATH, config.DB_PATH.with_name(config.DB_PATH.name + ".new")
    with _lock:
        _open(create=True)  # fails here if the app has the database open
        _close()
        _remove(new)
        config.DB_PATH = new
        try:
            _fill(cat, data, tags)
        finally:
            _close()
            config.DB_PATH = path
        _remove(path)
        os.replace(new, path)


def _close() -> None:
    global _db, _conn
    if _conn:
        _conn.close()
        _db.close()
    _db = _conn = None


def _remove(path) -> None:
    for old in (path, path.with_name(path.name + ".wal")):
        old.unlink(missing_ok=True)


def _fill(cat: dict, data: dict, tags: list[dict]) -> None:
    with _lock:
        _open(create=True)
        for name, columns in NODES.items():
            typed = ", ".join(c if " " in c else f"{c} STRING" for c in columns.split(", "))
            run(f"CREATE NODE TABLE {name}({typed}, PRIMARY KEY({columns.split(', ')[0]}))")
        for name, columns in LINKS.items():
            run(f"CREATE REL TABLE {name}({columns})")
        with transaction():
            for p in cat["pain_points"]:
                _node("PainPoint", id=p["id"], name=p["name"])
            for o in cat["offerings"]:
                _node("Offering", **{k: o[k] for k in ("id", "name", "kind", "summary", "value", "buyer_role", "url") if o[k] is not None})
                for p in o["solves"]:
                    _link("Offering", o["id"], "SOLVES", "PainPoint", p)
            for s in cat["case_studies"]:
                _node("CaseStudy", **{k: s[k] for k in ("id", "title", "summary", "industry", "url") if s[k]})
                _link("CaseStudy", s["id"], "PROVES", "Offering", s["offering"])
                for p in s["addresses"]:
                    _link("CaseStudy", s["id"], "ADDRESSES", "PainPoint", p)
            names = {o["id"]: o["name"] for o in cat["offerings"]}
            for c in data["clients"]:
                run("MERGE (:Industry {name: $name})", name=c["industry"])
                _node("Client", id=c["id"], name=c["name"], health=c["health"])
                _link("Client", c["id"], "IN_INDUSTRY", "Industry", c["industry"])
                _node("SOW", id=c["sow_id"], end_date=c["sow_end"])
                _link("Client", c["id"], "HAS_SOW", "SOW", c["sow_id"])
                for o in c["bought"]:
                    _link("Client", c["id"], "BOUGHT", "Offering", o)
                    _node("Engagement", id=f"{c['id']}-{o}", name=names[o])
                    _link("Engagement", f"{c['id']}-{o}", "UNDER", "SOW", c["sow_id"])
            for s in data["sources"]:
                _node("Source", **{k: s[k] for k in ("id", "kind", "title", "text", "date")})
                _link("Client", s["client"], "HAS_SOURCE", "Source", s["id"])
            for t in tags:
                _link("Source", t["source"], "SHOWS", "PainPoint", t["pain"], quote=t["quote"], method=t["method"])
            for p in data["people"]:
                _node("Stakeholder", **{k: p[k] for k in ("id", "name", "role", "email")})
                _link("Stakeholder", p["id"], "WORKS_AT", "Client", p["client"])
                for o in p["owns"]:
                    _link("Stakeholder", p["id"], "OWNS", "PainPoint", o)
            for u in data["users"]:
                _node("User", id=u["id"], name=u["name"], role=u["role"])
                for c in u["access"]:
                    _link("User", u["id"], "CAN_ACCESS", "Client", c)
            for d in data["deals"]:
                _node("Deal", **{k: d[k] for k in ("id", "stage", "value", "next_step", "updated")})
                _link("User", d["owner"], "OWNS_DEAL", "Deal", d["id"])
                _link("Deal", d["id"], "DEAL_WITH", "Client", d["client"])
                _link("Deal", d["id"], "DEAL_FOR", "Offering", d["offering"])


# ---------- existing clients ----------

@saved
def accounts(uid: str) -> list[dict]:
    bought = {r["id"]: r["names"] for r in run("""MATCH (:User {id: $uid})-[:CAN_ACCESS]->(c:Client)-[:BOUGHT]->(o:Offering)
        RETURN c.id AS id, collect(o.name) AS names""", uid=uid)}
    rows = run("""MATCH (:User {id: $uid})-[:CAN_ACCESS]->(c:Client)-[:IN_INDUSTRY]->(i:Industry) OPTIONAL MATCH (c)-[:HAS_SOW]->(s:SOW)
        RETURN c.id AS id, c.name AS name, c.health AS health, i.name AS industry, s.end_date AS sow_end ORDER BY sow_end, id""", uid=uid)
    return [{**r, "bought": bought.get(r["id"], [])} for r in rows]


@saved
def account(uid: str, cid: str) -> dict | None:
    rows = run(ACCESS + """MATCH (c)-[:IN_INDUSTRY]->(i:Industry) OPTIONAL MATCH (c)-[:HAS_SOW]->(s:SOW)
        RETURN c.id AS id, c.name AS name, c.health AS health, i.name AS industry, s.id AS sow_id, s.end_date AS sow_end""", uid=uid, cid=cid)
    if not rows:
        return None
    people = run(ACCESS + "MATCH (p:Stakeholder)-[:WORKS_AT]->(c) RETURN p.name AS name, p.role AS role, p.email AS email ORDER BY name",
                 uid=uid, cid=cid)
    return {**rows[0], "people": people}


@saved
def whitespace(uid: str, cid: str) -> list[dict]:
    return run(ACCESS + """MATCH (o:Offering) OPTIONAL MATCH (c)-[b:BOUGHT]->(o)
        RETURN o.id AS id, o.name AS name, o.summary AS summary, count(b) > 0 AS bought ORDER BY bought DESC, name""", uid=uid, cid=cid)


@saved
def sources(uid: str, cid: str) -> list[dict]:
    rows = run(ACCESS + """MATCH (c)-[:HAS_SOURCE]->(s:Source) OPTIONAL MATCH (s)-[:SHOWS]->(p:PainPoint)
        RETURN s.id AS id, s.kind AS kind, s.title AS title, s.text AS text, s.date AS date, collect(p.name) AS pains
        ORDER BY date DESC, id DESC""", uid=uid, cid=cid)
    return [{"s": r} for r in _lists(rows, "pains")]


def _cases() -> list[dict]:
    """Every case study with its offering and the problems it covers. Anonymised, so open to all users."""
    return run("""MATCH (cs:CaseStudy)-[:PROVES]->(o:Offering) MATCH (cs)-[:ADDRESSES]->(p:PainPoint)
        RETURN cs.id AS id, cs.title AS title, cs.summary AS summary, cs.industry AS industry, cs.url AS url, cs.deal_id AS deal_id,
               o.id AS offering, collect(p.id) AS pains ORDER BY id""")


@saved
def gaps(uid: str, cid: str) -> list[dict]:
    """Offerings the client has not bought that solve a problem its own records show."""
    rows = run(ACCESS + """MATCH (c)-[:HAS_SOURCE]->(s:Source)-[x:SHOWS]->(p:PainPoint)<-[:SOLVES]-(o:Offering)
        WHERE NOT EXISTS { MATCH (c)-[:BOUGHT]->(o) }
        RETURN o.id AS oid, o.name AS oname, o.summary AS summary, o.url AS url, o.value AS value, s.id AS id, s.kind AS kind, s.title AS title,
               s.text AS text, s.date AS date, x.quote AS quote, x.method AS method, p.id AS pain_id, p.name AS pain
        ORDER BY oid, id""", uid=uid, cid=cid)
    if not rows:
        return []
    client = account.__wrapped__(uid, cid)
    people = _lists(run(ACCESS + """MATCH (st:Stakeholder)-[:WORKS_AT]->(c) OPTIONAL MATCH (st)-[:OWNS]->(p:PainPoint)
        RETURN st.name AS name, st.role AS role, st.email AS email, collect(p.id) AS owns ORDER BY name""", uid=uid, cid=cid), "owns")
    peers = _lists(run(ACCESS + """MATCH (c)-[:IN_INDUSTRY]->(:Industry)<-[:IN_INDUSTRY]-(peer:Client) WHERE peer.id <> c.id
        OPTIONAL MATCH (peer)-[:BOUGHT]->(o:Offering) RETURN peer.id AS id, collect(o.id) AS bought""", uid=uid, cid=cid), "bought")
    cases, out = _cases(), {}
    for r in rows:
        oid = r["oid"]
        if oid not in out:
            out[oid] = {"offering": {"id": oid, "name": r["oname"], "summary": r["summary"], "url": r["url"], "value": r["value"]},
                        "industry": client["industry"], "sow_end": client["sow_end"], "evidence": [], "people": people,
                        "cases": [{k: c[k] for k in ("id", "title", "summary", "industry", "url", "pains")} for c in cases if c["offering"] == oid],
                        "peers": len(peers), "peers_bought": sum(oid in p["bought"] for p in peers)}
        out[oid]["evidence"].append({k: r[k] for k in ("id", "kind", "title", "text", "date", "quote", "method", "pain_id", "pain")})
    return list(out.values())


def other_client_names(cid: str | None) -> list[str]:
    """For the leak check only. Never shown."""
    return [r["name"] for r in run("MATCH (c:Client) WHERE c.id <> $cid RETURN c.name AS name", cid=cid or "")]


# ---------- leads ----------

@saved
def leads(uid: str) -> list[dict]:
    """Public information, so every user sees the same leads."""
    rows = run("""MATCH (:User {id: $uid}) MATCH (p:Prospect)-[:IN_INDUSTRY]->(i:Industry)
        RETURN p.id AS id, p.name AS name, i.name AS industry ORDER BY id""", uid=uid)
    found = run("""MATCH (p:Prospect)-[x:SHOWS]->(pp:PainPoint)<-[:SOLVES]-(o:Offering)
        WHERE o.kind <> 'concept'  // leads are real companies, so only real offerings are suggested
        RETURN p.id AS pid, pp.id AS pain_id, pp.name AS pain, o.id AS oid, o.name AS oname, o.summary AS summary, o.buyer_role AS buyer_role,
               o.url AS ourl, o.value AS value, x.quote AS quote, x.url AS url, x.date AS date, x.type AS type, x.title AS title, x.source AS source, x.method AS method
        ORDER BY pid, pain_id, oid, date DESC, url""")
    contacts = run("MATCH (k:Contact)-[:CONTACT_AT]->(p:Prospect) RETURN p.id AS pid, k.name AS name, k.role AS role, k.url AS url, k.quote AS quote ORDER BY k.id")
    claims = {r["pid"]: {"id": r["id"], "name": r["name"]} for r in
              run("MATCH (u:User)-[:CLAIMED]->(p:Prospect) RETURN p.id AS pid, u.id AS id, u.name AS name")}
    cases = _cases()
    for row in rows:
        matches = {}
        for f in (f for f in found if f["pid"] == row["id"]):
            m = matches.setdefault((f["pain_id"], f["oid"]), {
                "pain_id": f["pain_id"], "pain": f["pain"], "signals": [],
                "offering": {"id": f["oid"], "name": f["oname"], "summary": f["summary"], "buyer_role": f["buyer_role"], "url": f["ourl"], "value": f["value"]},
                "cases": [{"id": c["id"], "title": c["title"], "summary": c["summary"], "url": c["url"], "same": c["industry"] == row["industry"],
                           "won": c["deal_id"] is not None} for c in cases if c["offering"] == f["oid"] and f["pain_id"] in c["pains"]]})
            m["signals"].append({k: f[k] for k in ("quote", "url", "date", "type", "title", "source", "method")})
        row["matches"] = list(matches.values())
        row["contacts"] = [{k: c[k] for k in ("name", "role", "url", "quote")} for c in contacts if c["pid"] == row["id"]]
        row["claimed"] = claims.get(row["id"])
    return rows


@saved
def last_scan(uid: str) -> dict | None:
    rows = run("MATCH (s:Scan) RETURN s.at AS at, s.sources AS sources, s.live AS live ORDER BY at DESC LIMIT 1")
    return {**rows[0], "sources": json.loads(rows[0]["sources"])} if rows else None


def store_scan(scan: dict) -> None:
    """The old leads stay if anything fails. Claims, deals and drafts are kept."""
    with transaction():
        run("MATCH (:Prospect)-[old:SHOWS]->(:PainPoint) DELETE old")
        run("MATCH (k:Contact) DETACH DELETE k")
        run("MATCH (s:Scan) DELETE s")
        # A fresh id each time: the old row may have the same timestamp.
        _node("Scan", id=str(uuid.uuid4()), at=scan["at"], live=scan["live"], sources=json.dumps(scan["sources"]))
        for p in scan["prospects"]:
            run("MERGE (:Industry {name: $name})", name=p["industry"])
            run("MERGE (p:Prospect {id: $id}) SET p.name = $name", id=p["id"], name=p["name"])
            run("MATCH (p:Prospect {id: $id}), (i:Industry {name: $name}) MERGE (p)-[:IN_INDUSTRY]->(i)", id=p["id"], name=p["industry"])
            for n, k in enumerate(p["contacts"]):
                cid = f"{n:02}-{uuid.uuid4()}"
                _node("Contact", id=cid, name=k["name"], role=k["role"], url=k["url"], quote=k["quote"])
                _link("Contact", cid, "CONTACT_AT", "Prospect", p["id"])
            for s in p["signals"]:
                _link("Prospect", p["id"], "SHOWS", "PainPoint", s["pain"],
                      **{k: s[k] for k in ("quote", "url", "date", "type", "title", "source", "method")})


def claim(uid: str, pid: str) -> bool:
    with transaction():
        if run("MATCH (:User)-[:CLAIMED]->(p:Prospect {id: $pid}) RETURN p.id AS id", pid=pid):
            return False
        return bool(run("MATCH (u:User {id: $uid}), (p:Prospect {id: $pid}) CREATE (u)-[:CLAIMED]->(p) RETURN p.id AS id", uid=uid, pid=pid))


# ---------- deals, drafts, activity ----------

def _my_deals(uid: str) -> list[dict]:
    out = []
    for label, allowed in (("Client", "MATCH (u)-[:CAN_ACCESS]->(x)"), ("Prospect", "")):
        out += [{**r, "is_lead": label == "Prospect"} for r in run(f"""
            MATCH (u:User {{id: $uid}})-[:OWNS_DEAL]->(d:Deal)-[:DEAL_WITH]->(x:{label}) {allowed}
            MATCH (d)-[:DEAL_FOR]->(o:Offering) MATCH (x)-[:IN_INDUSTRY]->(i:Industry)
            RETURN d.id AS id, d.stage AS stage, d.value AS value, d.next_step AS next_step, d.updated AS updated, o.id AS offering_id,
                   o.name AS offering, x.id AS target_id, x.name AS target, i.name AS industry, u.name AS owner""", uid=uid)]
    return sorted(out, key=lambda r: (-r["value"], r["id"]))


@saved
def deals(uid: str) -> list[dict]:
    return [{"deal": {k: r[k] for k in ("id", "stage", "value", "next_step", "updated")},
             **{k: r[k] for k in ("offering_id", "offering", "target_id", "target", "is_lead", "owner")}} for r in _my_deals(uid)]


def create_deal(uid: str, kind: str, target: str, offering: str, day: str) -> str | None:
    """Creates the deal once. Returns its id, or None without access."""
    label, right = _label(kind)
    did = f"{kind}:{target}:{offering}"
    with transaction():
        rows = run(f"""MATCH (:User {{id: $uid}})-[:{right}]->(x:{label} {{id: $target}}) MATCH (o:Offering {{id: $offering}})
            RETURN o.value AS value""", uid=uid, target=target, offering=offering)
        if not rows:
            return None
        if not run("MATCH (d:Deal {id: $id}) RETURN d.id AS id", id=did):
            _node("Deal", id=did, stage="New", value=rows[0]["value"], next_step="Send approved message", updated=day)
            _link("User", uid, "OWNS_DEAL", "Deal", did)
            _link("Deal", did, "DEAL_WITH", label, target)
            _link("Deal", did, "DEAL_FOR", "Offering", offering)
    return did


def set_stage(uid: str, did: str, stage: str, next_step: str, day: str) -> dict | None:
    """Winning adds an anonymised case study and the purchase. Leaving Won removes both."""
    with transaction():
        deal = next((d for d in _my_deals(uid) if d["id"] == did), None)
        if not deal:
            return None
        label = "Prospect" if deal["is_lead"] else "Client"
        run("MATCH (d:Deal {id: $id}) SET d.stage = $stage, d.next_step = $next, d.updated = $day", id=did, stage=stage, next=next_step, day=day)
        if (stage == "Won") != (deal["stage"] == "Won"):
            if stage == "Won":
                case, oid = f"won-{uuid.uuid4()}", deal["offering_id"]
                _node("CaseStudy", id=case, deal_id=did, industry=deal["industry"], title=f"Recent {deal['industry'].lower()} win: {deal['offering']}",
                      summary="Anonymised from a recent win. Results will be added after delivery.")
                _link("CaseStudy", case, "PROVES", "Offering", oid)
                _link(label, deal["target_id"], "BOUGHT", "Offering", oid, deal_id=did)
                solved = {r["id"] for r in run("MATCH (:Offering {id: $id})-[:SOLVES]->(p:PainPoint) RETURN p.id AS id", id=oid)}
                steps = "-[:SHOWS]->" if deal["is_lead"] else "-[:HAS_SOURCE]->(:Source)-[:SHOWS]->"
                seen = {r["id"] for r in run(f"MATCH (:{label} {{id: $id}}){steps}(p:PainPoint) RETURN DISTINCT p.id AS id", id=deal["target_id"])}
                for p in sorted(solved & seen or solved):
                    _link("CaseStudy", case, "ADDRESSES", "PainPoint", p)
            else:
                run("MATCH (cs:CaseStudy) WHERE cs.deal_id = $id DETACH DELETE cs", id=did)
                run(f"MATCH (:{label} {{id: $target}})-[b:BOUGHT]->(:Offering) WHERE b.deal_id = $id DELETE b", target=deal["target_id"], id=did)
    return {k: deal[k] for k in ("offering", "target", "target_id")}


@saved
def drafts(uid: str) -> list[dict]:
    out = []
    for label, right in (_label("client"), _label("prospect")):
        out += run(f"""MATCH (u:User {{id: $uid}})-[:WROTE]->(d:Draft)-[:ABOUT]->(x:{label}) MATCH (u)-[:{right}]->(x)
            RETURN d.id AS id, d.kind AS kind, d.offering AS offering, d.subject AS subject, d.body AS body, d.status AS status,
                   d.method AS method, d.updated AS updated, d.recipient AS recipient, d.points AS points, x.id AS target_id, x.name AS target""", uid=uid)
    out.sort(key=lambda r: r["updated"], reverse=True)
    return [{"target_id": r.pop("target_id"), "target": r.pop("target"), "d": r} for r in out]


def save_draft(uid: str, kind: str, target: str, offering: str, fields: dict) -> bool:
    label, right = _label(kind)
    did = f"{uid}:{kind}:{target}:{offering}"
    with transaction():
        if not run(f"MATCH (:User {{id: $uid}})-[:{right}]->(x:{label} {{id: $target}}) RETURN x.id AS id", uid=uid, target=target):
            return False
        if not run("MATCH (d:Draft {id: $id}) RETURN d.id AS id", id=did):
            _node("Draft", id=did, kind=kind, offering=offering)
            _link("User", uid, "WROTE", "Draft", did)
            _link("Draft", did, "ABOUT", label, target)
        run(f"MATCH (d:Draft {{id: $id}}) SET {', '.join(f'd.{k} = ${k}' for k in fields)}", id=did, **fields)
    return True


def log_activity(uid: str, target: str, text: str, at: str) -> None:
    with transaction():
        for label, right in (_label("client"), _label("prospect")):
            if run(f"MATCH (:User {{id: $uid}})-[:{right}]->(x:{label} {{id: $target}}) RETURN x.id AS id", uid=uid, target=target):
                aid = str(uuid.uuid4())
                _node("Activity", id=aid, text=text, at=at)
                _link("Activity", aid, "DONE_BY", "User", uid)
                _link("Activity", aid, "ABOUT", label, target)


@saved
def activity(uid: str, target: str) -> list[dict]:
    out = []
    for label, right in (_label("client"), _label("prospect")):
        out += run(f"""MATCH (:User {{id: $uid}})-[:{right}]->(x:{label} {{id: $target}}) MATCH (a:Activity)-[:ABOUT]->(x)
            MATCH (a)-[:DONE_BY]->(b:User) RETURN a.text AS text, a.at AS at, b.name AS by ORDER BY at DESC LIMIT 20""", uid=uid, target=target)
    return out
