# DealMate

An AI sales coworker that finds the next deal in data Incedo already has.

- **Existing clients:** compares what a client buys with the catalogue, finds problems in its tickets, reports, notes and news, and ranks the gaps with evidence.
- **New clients:** scans public filings and news live, and ranks companies by signal strength, recency and likeness to past wins.
- **Workspace:** each salesperson logs in and sees only their own accounts, deals and drafts.

All client data, deals and values are synthetic. Offerings come from Incedo's public website, with links, except those marked "(concept)", which are made up for the demo. Which problem each one solves is our own mapping. Case studies are either published by Incedo (linked) or marked illustrative. Leads are real companies with links to public sources.

## Set up (PowerShell)

The graph database, [LadybugDB](https://ladybugdb.com/), is a Python package. There is no server or password.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python scripts/load_graph.py
python -m uvicorn dealmate.web.app:app --port 8000
```

Open http://127.0.0.1:8000 and log in as `manan` or `daniel`. The password for both is `dealmate-demo`.

To connect the services below, copy `.env.example` to `.env`, fill it in and restart the app.

| Setting | Without it |
|---|---|
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | Keyword rules find problems and a template writes emails. The sidebar says so. |
| `SEC_USER_AGENT` | SEC filings are skipped. This is the main free source of leads. |
| `CURRENTS_API_KEY` | Currents API news is skipped (free key from currentsapi.services). |

Google News RSS needs no setting and always runs.

After adding the LLM settings, stop the app and run `load_graph.py` again so the model reads the records.

## Before each demo

Stop the app first: only one program can have the database open.

```powershell
python scripts/load_graph.py     # resets deals and drafts, moves all dates to today
python scripts/save_backup.py    # saves a read-only copy of every page
```

If the database cannot be opened, the saved pages still open, with a notice. Changes are refused. If a live scan fails, the last good scan stays on screen with its date.

## Demo script

1. Log in as `manan`. The home page leads with the best opportunity.
2. Choose **See the evidence**. Walk along the path from records to problem, offering and case study. Click a record to show its text.
3. Show **Who to contact**, choose **Prepare email draft**, edit it, then **Approve and add to deals**. Nothing is sent.
4. Open **Leads** and choose **Scan market** (about 30 seconds). Open a lead, show the source link and claim it. Note the score of a "Regulatory reporting risk" lead.
5. Copy the address of the Calder & Wren opportunity, log out, log in as `daniel` and paste it: "Not available".
6. Optional, needs the AI model: on the Calder & Wren account page choose **Investigate with agent**. Open **How the agent got here** to show the steps it chose, the checked quotes and the draft it saved for approval.
7. Log back in as `manan`. In **Deals**, set the Marlowe Savings Bank "AI & Data Services" deal to **Won**. Open **Leads**: regulatory leads have moved up, backed by one more anonymised case study.

## How it works

| File | Job |
|---|---|
| `dealmate/graph.py` | The LadybugDB schema and all Cypher queries. Client queries go through the user's access. |
| `dealmate/extract.py` | Tags records with a problem and an exact quote |
| `dealmate/opportunities.py`, `prospects.py` | The two engines |
| `dealmate/scoring.py` | All score maths |
| `dealmate/market/` | SEC EDGAR, Google News, Currents and the scan |
| `dealmate/guardrails.py` | Quote check and client-name check |
| `dealmate/deals.py` | Drafts, approvals and deal stages |
| `dealmate/agent/` | Optional LangGraph research agent: picks its own tools, then code checks its quotes |
| `dealmate/web/` | Pages |

Safeguards in code: quotes must exist in the source, drafts that name another client are blocked, prompts never mix clients, peer counts appear only for three or more clients, and every message needs approval. The research agent has no tool to approve, send, claim or move a deal, never overwrites an existing draft, and its quotes are kept only if they are in records it was shown.

## Tests

Run `pytest`. It uses a temporary database and never touches your demo data.

## Limits

- Demo login only. A real rollout needs single sign-on and a database server with its own permissions. LadybugDB runs inside one app on one machine.
- Keyword rules miss signals and sometimes pick weak ones. Check a lead's source before using it.
- The name check catches full client names, not nicknames or descriptions.
- Job postings, call transcripts, CRM and Jira are phase 2, after legal and data-owner approval.
