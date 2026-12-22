# DealMate: handover notes

Read this first. It records decisions and open work from the build sessions. How to install, run and demo the app is in README.md.

## What it is

An entry for an Incedo internal idea competition: an AI sales coworker that finds upsell and cross-sell opportunities.

- **Existing clients (main engine):** finds problems in a client's tickets, status reports, meeting notes and news, then ranks Incedo offerings the client has not bought. Score = signal strength x fit x timing, all in `dealmate/scoring.py`.
- **New clients:** a live scan of SEC EDGAR filings (plus Google News RSS and Currents API news when they answer) finds real banks with a public reason to talk. Ranked by strength x recency x likeness to past wins.
- **Engines linked:** marking a deal Won creates an anonymised case study, which raises matching leads.
- **Workspace:** each salesperson logs in and sees only their own accounts, deals and drafts.

The demo must not look like another CRM. Three moments matter most: the evidence path (records -> problem -> offering -> case study), the live market scan, and the second salesperson being unable to open the first one's client. Polish those before anything else.

## Stack and why

| Choice | Reason |
|---|---|
| LadybugDB, embedded graph with Cypher | No server or password. Replaced Neo4j at the user's request. |
| `ladybug==0.18.3`, pinned | The Windows builds of 0.19.1 to 0.23.1 that were checked miss the OpenSSL DLLs they need. Do not upgrade without testing on Windows. |
| FastAPI, Jinja2 templates, HTMX | Node is not installed. The app runs as one Python process. Replaced Streamlit to look like a product. |
| Plain Python pipeline | The engines use no LangGraph or vector store. A fixed list of 15 problems in `data/catalogue/pain_points.json` does the matching. |
| LangGraph, research agent only | `dealmate/agent/` is an optional "Investigate with agent" button on account and lead pages. The model picks one tool per step through `llm.ask` (JSON, no native tool calling), up to 8 steps. Hidden when the model or `langgraph` is missing. |
| Python 3.12, `.venv` in the project | Tested version |

## Rules to keep

- **Evidence:** every tag needs an exact quote that exists in its source (`guardrails.quote_in_text`). An opportunity without verified evidence is not shown.
- **Access:** every client query in `dealmate/graph.py` goes through the user's `CAN_ACCESS`. Not found and not allowed return the same 404.
- **No leaks:** drafts that name another client are blocked. Prompts never mix two clients' records. "Similar clients bought this" only appears with three or more peers.
- **Nothing is sent:** emails are drafts that the account manager edits and approves.
- **Agent:** its tools wrap the access-checked functions with the user id fixed in code. It has no tool to approve, send, claim or move deals. It may save a draft (never overwriting an existing one) and log notes labelled "Agent:". Final quotes are kept only if they are in text a tool showed it.
- **Real companies:** leads are real banks, so they are never offered concept products, and their emails only mention case studies Incedo has published.
- **No LinkedIn**, and no guessed email addresses.
- **Commits:** author `manran03` with the GitHub no-reply address, already set in this repo's Git config. No `Co-Authored-By: Claude` line. Do not push without the user asking.

## Data

- **Synthetic:** all clients, tickets, deals and values come from `scripts/generate_data.py` (seed 7, dates relative to today). Edit that file, not `data/clients/*.json`, which is rewritten on every load. The planted answers are in `tests/answer_key.json`; the app never reads it.
- **Main client:** Calder & Wren Bank, owned by `manan` (Manan Ranka). Four planted opportunities: Incedo Navigator (reconciliation), AI & Data Services (data quality), Experience Design (onboarding), Cloud Cost Control (cloud cost). The second user `daniel` owns Pellworth Credit Union. Password for both: `dealmate-demo`.
- **Offerings:** ten are from Incedo's public website, with links. Three are marked "(concept)" and made up. Which problem each offering solves is our own mapping and has not been checked by anyone at Incedo.
- **Case studies:** three were published by Incedo (linked). Four are labelled illustrative. Only the B2B payments one was read in full.
- **Leads:** `data/prospects/saved_scan.json` is a real scan of SEC filings, used when a live scan fails.

## Running it

- `python scripts/load_graph.py` regenerates the data, tags it and builds a fresh database at `%LOCALAPPDATA%\dealmate\graph.lbug`. It resets deals and drafts.
- Only one process can open the database. Stop the app before running `load_graph.py` or `save_backup.py`.
- `python scripts/save_backup.py` saves every page per user, so the demo still works read-only if the database cannot be opened.
- `load_graph.py` changes tracked files. Before `git pull`, run `git restore data/clients tests/answer_key.json`.
- `.env` holds the LLM proxy details (OpenAI-compatible), `SEC_USER_AGENT`, `CURRENTS_API_KEY` and `SESSION_SECRET`. Without the proxy, keyword rules tag records and a template writes emails.

## Tests

`pytest` (42 tests; `tests/test_agent.py` drives the agent with a scripted model) uses a temporary database and never touches demo data. `test_every_linked_page_opens` crawls every page for both users. In LadybugDB, `collect()` returns null instead of an empty list; use `graph._lists()`.

## Status, 21 December 2026

Works and tested: both engines, login and access, drafts and approval, deal board, won-deal link, live scan (about 45 seconds), offline read-only mode, and a full browser walkthrough of the demo.

AI model, tuned on 21 December with the Incedo proxy and `gpt-6-luna` (cheapest; set in `.env`):
- **Tagging:** 96% of labelled problem tickets found (keyword rules: 70%), no noise tickets tagged. Pain points go to the model with their keywords as "signs".
- **Leads:** news headlines about stock, ratings, dividends and similar are dropped in code (`prospects.ROUTINE`) before the model; calls are filled by text size (`prospects.batches`). The last scan gave 13 leads, scores up to the mid 40s, few named contacts.
- **Emails:** checked for invented numbers, internal wording and other client names; none found in the sample.
- **Cost:** a full load costs about $0.007, a scan about $0.01, a draft about $0.0003. Every paid call is logged in `var/llm/usage.jsonl`. Replies are cached in `var/llm`, so changing a prompt re-pays only that step.
- Recall is measured against `tests/answer_key.json`, which the same person wrote; treat it as a sanity check, not an accuracy claim.

Not done yet:
1. **Office laptop:** set up and working on this machine (pip, proxy, SEC). Python needs `truststore` to trust the office network's certificates.
2. **News sources:** SEC EDGAR, Google News RSS (no key) and Currents (`CURRENTS_API_KEY`). GDELT, Tavily and Finnhub were removed (GDELT throttled this network). Without Tavily, banks outside the watchlist come only from SEC full-text search.
3. **Offering map:** someone at Incedo should check which problem each offering solves. Some lead matches are loose (e.g. AI news mapped to model governance).
4. **Repository visibility:** it was still public on 21 December. The user planned to make it private.
5. **Research agent:** built 22 December and tested with a scripted model only. Not yet run against the Incedo proxy; check its tool choices and cost on Calder & Wren Bank first.
6. **Manager view:** planned, not built. Lowest priority.

Ticket titles still repeat up to six times. Finding all four planted opportunities is not an accuracy result, because the same person wrote the tickets and the keyword rules.
