"""Writes the synthetic clients, sources, users and deals. Same seed, same data; only dates follow today."""
import hashlib
import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "clients"
HERO, SECOND = "calder-wren", "pellworth"
DEMO_PASSWORD = "dealmate-demo"

# (id, name, industry, bought, SOW days left, health)
CLIENTS = [
    (HERO, "Calder & Wren Bank", "Banking", ["managed-apps", "qa-auto", "data-platform"], 70, "Amber"),
    (SECOND, "Pellworth Credit Union", "Banking", ["managed-apps", "recon-auto"], 150, "Green"),
    ("marlowe", "Marlowe Savings Bank", "Banking", ["recon-auto", "qa-auto"], 210, "Green"),
    ("tarnbrook", "Tarnbrook Bancorp", "Banking", ["recon-auto", "data-gov"], 320, "Green"),
    ("osterley", "Osterley Commercial Bank", "Banking", ["recon-auto", "data-gov", "core-mod"], 45, "Amber"),
    ("quillfeather", "Quillfeather Bank", "Banking", ["data-gov", "finops"], 400, "Green"),
    ("redmarsh", "Redmarsh Lending", "Banking", ["digital-onb", "managed-apps"], 130, "Green"),
    ("bexcombe", "Bexcombe Insurance", "Insurance", ["digital-onb", "cx-ai"], 95, "Green"),
    ("harrowgild", "Harrowgild Mutual", "Insurance", ["data-platform"], 260, "Amber"),
    ("lindenmoor", "Lindenmoor Life", "Insurance", ["qa-auto", "cx-ai"], 180, "Green"),
    ("stavely", "Stavely Wealth Partners", "Wealth management", ["data-platform", "finops"], 110, "Green"),
    ("crestfallow", "Crestfallow Advisers", "Wealth management", ["managed-apps"], 300, "Green"),
    ("ironvale", "Ironvale Asset Management", "Wealth management", ["data-gov"], 75, "Red"),
    ("paxford", "Paxford Payments", "Payments", ["fraud-ai", "managed-apps"], 220, "Green"),
    ("wexmoor", "Wexmoor Card Services", "Payments", ["fraud-ai", "qa-auto"], 60, "Amber"),
]
ACCESS = {
    "asha": [HERO, "marlowe", "redmarsh", "bexcombe", "stavely", "wexmoor"],
    "daniel": [SECOND, "tarnbrook", "osterley", "harrowgild", "ironvale", "paxford"],
}
NAMES = {"asha": "Asha Verma", "daniel": "Daniel Osei"}

SYS = ["GL", "card ledger", "treasury ledger", "loan system", "payments hub", "securities ledger"]
TEAM = ["Finance Ops", "Treasury Ops", "Risk Reporting", "Branch Ops", "Card Ops"]
SITE = ["London", "Leeds", "Pune", "Dublin", "Boston"]

# (title, body). Slots are filled at random.
THEMES = {
    "reconciliation": [
        ("Daily {sys} reconciliation not finished", "The {sys} reconciliation was still open at {hh}:00. {team} cleared {n} items by hand from a spreadsheet."),
        ("{n} unmatched breaks in {sys}", "There are {n} unmatched breaks left over from yesterday in the {sys}. {team} has asked for extra people to clear them."),
        ("Nostro balances late again", "Nostro matching for the {sys} finished {h} hours late, so {team} missed the cut-off."),
        ("Matching rules miss part payments", "Current matching rules do not handle part payments from the {sys}. About {n} items a day go to manual review."),
        ("Month-end breaks queue growing", "The breaks queue for the {sys} stands at {n} and {team} expects month-end to slip by {h} hours."),
        ("{team} still matching by hand", "{team} is tying out the {sys} line by line in Excel. It took {h} hours today for {n} rows."),
    ],
    "data_quality": [
        ("Duplicate customer records in {sys}", "{n} duplicate customer records found in the {sys}. {team} cannot tell which one is correct."),
        ("Risk report shows inconsistent figures", "The weekly risk report has inconsistent figures against the {sys}. There is no data owner to confirm the right number."),
        ("Missing lineage for {sys} fields", "Audit asked where {n} fields come from. There is missing lineage between the {sys} and the report."),
    ],
    "reg_reporting": [
        ("Regulatory return needs rework", "The regulatory return was sent back with {n} queries. {team} spent {h} hours tracing numbers to the {sys}."),
    ],
    "onboarding": [
        ("Business account opening takes days", "Account opening for a business customer in {site} has waited {h} days for documents to be re-keyed."),
        ("KYC documents requested twice", "{site} branch asked the customer for the same KYC documents twice because the first upload was not linked."),
        ("Identity check queue backed up", "The identity check queue holds {n} applications. {site} customers are calling for updates."),
    ],
    "cloud_cost": [
        ("Cloud bill above forecast", "This month's cloud bill is {n} percent of plan for the analytics account. No one can say which team caused it."),
        ("Idle cluster left running in {site}", "An idle cluster in the {site} environment ran for {h} days with no jobs."),
    ],
    "test_regressions": [
        ("Regression after {sys} release", "A regression in the {sys} screen was found by {team} after release and has been patched."),
    ],
    "batch_failures": [
        ("Overnight batch overran", "The overnight batch for the {sys} finished {h} hours late. Restarted by the support team."),
        ("Batch job retry needed", "One batch job feeding the {sys} failed and passed on retry."),
    ],
    "contact_centre": [("Long call wait reported", "Customers in {site} reported a long call wait on Monday morning.")],
    "fraud_alerts": [("False positive on card block", "A card was blocked by a false positive. {team} released it the same day.")],
    "noise": [
        ("Password reset for {team}", "User in {team} locked out after leave. Reset completed."),
        ("New starter access, {site}", "Please give a new starter in {site} access to the {sys}."),
        ("VPN drops in {site}", "VPN disconnects every {h} hours for users in {site}. Router replaced."),
        ("Printer fault, {site} floor {h}", "Printer is offline in {site}. Engineer booked."),
        ("Change report column order", "{team} would like the date column first in the {sys} export."),
        ("Shared mailbox for {team}", "{team} needs a shared mailbox with {h} members."),
        ("Font too small on {sys} screen", "Request from {team} to increase the font on the {sys} screen."),
        ("Laptop replacement, {site}", "Battery fault on a laptop in {site}. Replacement sent."),
        ("Update distribution list", "Remove {h} leavers from the {team} distribution list."),
    ],
}
HERO_MIX = {"reconciliation": 31, "data_quality": 11, "reg_reporting": 4, "onboarding": 9, "cloud_cost": 8,
            "test_regressions": 9, "batch_failures": 12, "contact_centre": 2, "fraud_alerts": 2}
SECOND_MIX = {"onboarding": 10, "data_quality": 4, "batch_failures": 4}

HERO_DOCS = [
    ("status", 84, "Status report, period 1", "Overall status is amber. Application support met its service levels.\nRisk: Finance is still running the reconciliation in spreadsheets and expects more manual work at quarter end.\nNext step: agree the support rota."),
    ("status", 56, "Status report, period 2", "Overall status is green. The test automation pack now covers payments.\nRisk: the regulatory return depends on figures that two teams calculate differently.\nNext step: confirm the release date."),
    ("status", 28, "Status report, period 3", "Overall status is amber.\nIssue: cloud spend on the analytics account passed its budget for the second month.\nIssue: duplicate customer records delayed the risk dashboard by a week."),
    ("status", 7, "Status report, period 4", "Overall status is amber. The data platform release went live.\nRisk: month-end reconciliation took four days against a target of two.\nNext step: plan the final quarter of the SOW."),
    ("note", 40, "Meeting note: finance operations review", "Attendees: Helena Marsh, Incedo delivery lead.\nHelena said the team cannot keep adding people to clear reconciliation breaks every month.\nShe asked what other banks of this size do.\nAction: delivery lead to share options."),
    ("note", 21, "Meeting note: data steering group", "Attendees: Tomas Reyl, Incedo data lead.\nTomas said there is no data owner for half of the fields in the risk report.\nThe audit committee wants a plan by next quarter.\nAction: none recorded."),
    ("note", 12, "Meeting note: digital channels catch-up", "Attendees: Priya Lindqvist, Incedo account lead.\nPriya said business customers give up during onboarding because it takes nine days.\nA budget round for digital projects opens next month."),
    ("news", 18, "Calder & Wren Bank sets target for small business growth", "Synthetic news item. The bank plans to double its small business customers in two years and said faster account opening is a priority."),
    ("news", 50, "Calder & Wren Bank opens a Leeds office", "Synthetic news item. The bank opened a new office in Leeds for its support teams."),
]
HERO_PEOPLE = [
    ("helena-marsh", "Helena Marsh", "Head of Finance Operations", ["reconciliation", "payments_delay"]),
    ("tomas-reyl", "Tomas Reyl", "Chief Data Officer", ["data_quality", "reg_reporting", "data_silos"]),
    ("priya-lindqvist", "Priya Lindqvist", "Head of Digital Channels", ["onboarding", "contact_centre", "customer_churn"]),
    ("owen-tarrant", "Owen Tarrant", "Head of Infrastructure", ["cloud_cost", "batch_failures", "legacy_core"]),
]
SECOND_PEOPLE = [
    ("miriam-kess", "Miriam Kess", "Chief Operating Officer", ["onboarding", "data_quality", "batch_failures"]),
]


def tickets(rng, client_id, prefix, mix, total, today):
    themes = [t for t, n in mix.items() for _ in range(n)]
    themes += ["noise"] * (total - len(themes))
    rng.shuffle(themes)
    rows = []
    for i, theme in enumerate(themes):
        title, body = rng.choice(THEMES[theme])
        slots = dict(sys=rng.choice(SYS), team=rng.choice(TEAM), site=rng.choice(SITE),
                     n=rng.randint(104, 480), h=rng.randint(2, 9), hh=rng.randint(11, 17))
        ago = int(180 * (1 - i / total)) + rng.randint(0, 3)
        rows.append({"id": f"{prefix}-{1001 + i}", "client": client_id, "kind": "ticket", "title": title.format(**slots),
                     "text": body.format(**slots), "date": str(today - timedelta(days=ago)), "_theme": theme})
    return rows


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


def build(today):
    rng = random.Random(7)
    clients = [dict(id=i, name=n, industry=ind, bought=b, health=h, sow_id=f"SOW-{i}",
                    sow_end=str(today + timedelta(days=d))) for i, n, ind, b, d, h in CLIENTS]
    sources = tickets(rng, HERO, "CWB", HERO_MIX, 200, today) + tickets(rng, SECOND, "PCU", SECOND_MIX, 40, today)
    for i, (kind, ago, title, text) in enumerate(HERO_DOCS, 1):
        sources.append({"id": f"CWB-{kind.upper()}-{i}", "client": HERO, "kind": kind, "title": title, "text": text,
                        "date": str(today - timedelta(days=ago)), "_theme": "doc"})
    truth = {s["id"]: s.pop("_theme") for s in sources}
    people = [dict(id=i, name=n, role=r, owns=o, client=c, email=f"{i.replace('-', '.')}@{c}.example")
              for c, group in ((HERO, HERO_PEOPLE), (SECOND, SECOND_PEOPLE)) for i, n, r, o in group]
    users = []
    for uid, access in ACCESS.items():
        salt = hashlib.sha256(uid.encode()).hexdigest()[:32]
        users.append(dict(id=uid, name=NAMES[uid], role="Account manager", access=access, salt=salt,
                          hash=password_hash(DEMO_PASSWORD, salt)))
    plan = [  # owner, client, offering, stage, next step
        ("asha", "marlowe", "data-gov", "Proposal", "Send revised scope"),
        ("asha", "redmarsh", "recon-auto", "Meeting", "Demo on Thursday"),
        ("asha", "bexcombe", "data-platform", "Contacted", "Follow up call"),
        ("asha", "stavely", "cx-ai", "New", "Find a sponsor"),
        ("asha", "wexmoor", "finops", "Proposal", "Agree price"),
        ("asha", "bexcombe", "qa-auto", "Lost", "Revisit next year"),
        ("daniel", "tarnbrook", "digital-onb", "Meeting", "Workshop with operations"),
        ("daniel", "osterley", "finops", "Contacted", "Waiting for reply"),
        ("daniel", "harrowgild", "cx-ai", "Proposal", "Legal review"),
        ("daniel", "ironvale", "data-platform", "New", "Book first call"),
        ("daniel", "paxford", "qa-auto", "Meeting", "Share plan"),
        ("daniel", SECOND, "finops", "Lost", "No budget"),
    ]
    values = {o["id"]: o["value"] for o in json.loads((ROOT / "data/catalogue/offerings.json").read_text("utf-8"))}
    deals = [dict(id=f"deal-{i:02}", owner=o, client=c, offering=off, stage=s, next_step=n,
                  value=int(values[off] * rng.uniform(.8, 1.2) // 5000 * 5000), updated=str(today - timedelta(days=rng.randint(1, 25))))
             for i, (o, c, off, s, n) in enumerate(plan, 1)]
    return dict(clients=clients, sources=sources, people=people, users=users, deals=deals), truth


def main(today=None):
    data, truth = build(today or date.today())
    OUT.mkdir(parents=True, exist_ok=True)
    for name, rows in data.items():
        (OUT / f"{name}.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False), "utf-8")
    # Answer key for tests only; the app never reads it.
    (ROOT / "tests" / "answer_key.json").write_text(json.dumps(
        {"planted": ["recon-auto", "data-gov", "digital-onb", "finops"], "themes": truth}, indent=1), "utf-8")
    print({k: len(v) for k, v in data.items()})


if __name__ == "__main__":
    main(date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else None)
