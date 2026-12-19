"""Existing-client engine: gaps in what a client buys, backed by evidence, scored and ranked."""
from collections import Counter
from datetime import date

from . import graph, scoring
from .guardrails import quote_in_text


def build(gap: dict, today: date) -> dict | None:
    evidence = [e for e in gap["evidence"] if quote_in_text(e["quote"], f"{e['title']}\n{e['text']}")]
    if not evidence:
        return None  # no verified evidence, no opportunity
    weight = Counter()
    for e in evidence:
        weight[e["pain_id"], e["pain"]] += scoring.SOURCE_WEIGHT.get(e["kind"], 1)
    (pain_id, pain), _ = weight.most_common(1)[0]
    evidence.sort(key=lambda e: (e["date"], e["id"]), reverse=True)
    unique = []
    for e in evidence:  # a record that shows two problems still counts once
        if e["id"] not in {u["id"] for u in unique}:
            unique.append(e)

    pains = {p for p, _ in weight}
    cases = sorted((c for c in gap["cases"] if pains & set(c["pains"])),
                   key=lambda c: (c["industry"] != gap["industry"], pain_id not in c["pains"], c["id"]))
    owners = [p for p in gap["people"] if pain_id in p["owns"]]
    enough = gap["peers"] >= scoring.MIN_PEERS and gap["peers_bought"] >= scoring.MIN_PEERS
    signal = scoring.signal_strength(unique, today)
    fit = scoring.fit(any(c["industry"] == gap["industry"] for c in cases), bool(cases),
                      gap["peers_bought"] / gap["peers"] if enough else None)
    timing = scoring.timing(gap["sow_end"], today)
    return {"offering": gap["offering"], "pain": pain, "pain_id": pain_id, "pains": [n for (_, n), _ in weight.most_common()],
            "evidence": unique, "counts": dict(Counter(e["kind"] for e in unique)), "case": cases[0] if cases else None,
            "contact": owners[0] if owners else None, "industry": gap["industry"],
            "peers": {"bought": gap["peers_bought"], "total": gap["peers"]} if enough else None,
            "sow_end": gap["sow_end"], "sow_days": -scoring.days_between(gap["sow_end"], today) if gap["sow_end"] else None,
            "signal": signal, "fit": fit, "timing": timing, "score": scoring.opportunity_score(signal, fit, timing)}


def ranked(uid: str, cid: str, today: date | None = None) -> list[dict]:
    today = today or date.today()
    found = [o for o in (build(g, today) for g in graph.gaps(uid, cid)) if o]
    return sorted(found, key=lambda o: (-o["score"], o["offering"]["id"]))


def for_user(uid: str) -> list[dict]:
    """Across all the user's accounts, best first."""
    found = [{**o, "client_id": a["id"], "client": a["name"]} for a in graph.accounts(uid) for o in ranked(uid, a["id"])]
    return sorted(found, key=lambda o: -o["score"])
