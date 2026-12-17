# Warehouse Manager Copilot

A local-first, human-in-the-loop operational copilot for an Indian multi-category FMCG/grocery warehouse (`WH-01`) with transfer-only backup facility support (`WH-02`). It pairs a read-only operational analytics engine (`INS-01`–`INS-10`), a preview-gated execution engine (`ACT-11`–`ACT-30`, `EXT-01`, `BATCH`), a LangGraph multi-agent orchestration layer with multi-provider LLM fallback, an immutable SQLite stock/audit ledger across simulated **WMS**, **ERP**, **TMS**, and **HR** systems, and a React 19 + Vite operations console.

> **Branch:** `rebuilding` (`97af21e`) · **Verification baseline:** `56` automated `pytest` tests passing offline (no external network required).

---

## Deliverable Index (Assignment §6 & §8)

| Deliverable | Requirement | Location |
| :--- | :--- | :--- |
| **Setup, Build, Run & Overview** | §7 Stack Rationale & §8(3) Runbook | [README.md](README.md) (this file) |
| **Requirements, Assumptions & Plan** | §8(1) Requirements, Decisions & Scope | [docs/01-requirements-assumptions-and-plan.md](docs/01-requirements-assumptions-and-plan.md) |
| **Architecture, Workflows & Contracts** | §6 & §8(2) Diagrams, Roles, Tools & APIs | [docs/02-architecture-workflows-and-contracts.md](docs/02-architecture-workflows-and-contracts.md) |
| **Sample Data & World Simulation** | §5 & §8(3) Seed Profiles & Event Simulator | [docs/03-sample-data-and-simulation.md](docs/03-sample-data-and-simulation.md) · [sample_data/](sample_data/) |
| **Verification & Test Results** | §8(4) Automated Suite, Traceability & Benchmarks | [docs/04-verification-and-test-results.md](docs/04-verification-and-test-results.md) · [TESTING_GUIDE.md](TESTING_GUIDE.md) |
| **AI Usage Evidence** | §8(5) Spec Evolution, Prompts, Fixes & Git History | [docs/05-ai-usage-evidence.md](docs/05-ai-usage-evidence.md) |
| **Demo Walkthrough & Known Limitations** | §6 & §8(6) Captured Flow & Scope Boundaries | [docs/06-demo-and-known-limitations.md](docs/06-demo-and-known-limitations.md) |
| **Source Assignment & Blueprint History** | Reference specs & pre-rebuild design drafts | [Documents/Warehouse_Manager_Copilot_Blueprint/](Documents/Warehouse_Manager_Copilot_Blueprint/) · [Documents/message (4).txt](Documents/message%20%284%29.txt) |

---

## Capability Scope

- **10 Read-Only Insights (`INS-01`–`INS-10`):** Inbound delivery tracking & overdue alerts, yesterday vs. daily plan variance, outbound deadline risk & provisional shortfalls, SKU stock & pick-bin replenishment alerts, storage zone fill vs. held zones, ageing/slow-moving/near-expiry/expired stock, latest cycle-count discrepancies, picker efficiency & accuracy (`MISSING_DATA` when 0 hours logged), shift staffing/workload coverage, and ranked daily operational priorities.
- **20 Operational Actions + 2 Extensions (`ACTIONS` registry = 22 handlers):**
  - Inbound & Dock (`ACT-11`–`ACT-15`): Create inbound delivery, book/reschedule dock appointment, assign unloading task, confirm receipt (`PARTIAL`/`RECEIVED` + batch `EXPIRY`), create putaway/QC/quarantine task.
  - Inventory & Stock Control (`ACT-16`–`ACT-20`): Replenishment (`AC-12` single or multi-item batch), cycle count, stock adjustment (guarded by `wms_adjustment_line`), quarantine/disposal (`AC-13` `QC FAIL` hold enforcement), and inter-warehouse `WH-02 -> WH-01` transfer request.
  - Outbound & Dispatch (`ACT-21`–`ACT-25`): Pick task allocation (`wms_pick_commitment`), order reprioritisation (`LOW`/`NORMAL`/`HIGH`/`URGENT`), dispatch slot booking, truck delay escalation (`D17` grouped alert), and dispatch handover (deducting committed batches).
  - Returns, Staffing, Safety, Records & Reporting (`ACT-26`–`ACT-30`): Customer return inspection (`RESTOCK`/`QUARANTINE`/`SCRAP`), overtime coverage or task reassignment (`REASSIGN`), maintenance/safety ticket, unified `UPDATE`/`ESCALATE`/`CLOSE` record workflow, and end-of-day summary (`D17` digest).
  - Extensions: **`EXT-01`** (outbound supplier/carrier mock outbox notification) and **`BATCH`** (atomic multi-action composite preview).

---

## Technology Stack & Justification (§7)

| Layer | Choice | Why Chosen |
| :--- | :--- | :--- |
| **Web API & Static Host** | **FastAPI** (`>=0.115,<1.0`) + **Uvicorn** (`>=0.30,<1.0`) + **Pydantic** (`>=2.7,<3.0`) | Provides validated request schemas across 16 `/api/*` routes and serves the built React SPA from `/` on one origin (`127.0.0.1:8000`) with zero CORS setup overhead. |
| **Agent Orchestration** | **LangGraph** (`>=1.0,<2.0`) + **`langgraph-checkpoint-sqlite`** (`>=3.0,<4.0`) | Models routing as an explicit 3-node graph (`coordinator -> insights -> execution`) with durable thread state, server-enforced stops before database writes, and bounded tool loops (`max_agent_steps`). |
| **LLM Gateway & Fallbacks** | **`ModelGateway`** via `langchain-openai`, `langchain-google-genai`, `langchain-groq` | Avoids lock-in to a single free-tier endpoint by supporting priority fallback across OpenAI-compatible gateways (`LLM_BASE_URL`), Gemini (`gemini-3.5-flash` / `gemini-3.5-flash-lite`), and Groq (`openai/gpt-oss-120b`), with retry/cooldown tracking and Gemini `thought_signature` preservation. |
| **Database & Simulation** | **SQLite** (WAL mode, `FK ON`, `BEGIN IMMEDIATE`) | Models all 4 simulated systems (**WMS**, **ERP**, **TMS**, **HR**) plus task/audit tables (**54** tables, **9** views, **19** SQL triggers, **25** indexes) in one inspectable local file with ACID transactions and append-only ledger invariants. |
| **Frontend Console** | **React 19** + **Vite 6** + **Lucide React** (`frontend/package.json`) | Fast bundle build (`frontend/dist`) implementing chat workspace, `ActionPreviewGate` (Approve / Edit / Reject), KPI pulse strip, and 4 zero-LLM operational explorer views. |
| **Verification** | **`pytest`** (`>=8.0,<10.0`) + FastAPI **`TestClient`** + CLI harnesses | Enables fast offline regression testing (56 tests across DB constraints, seeding, insights math, approval gate, scripted multi-agent graph, and HTTP lifecycle). |

---

## Repository Structure

```text
warehouse-manager-copilot/
├── README.md                              # Project overview, setup, runbook & §7 rationale
├── TESTING_GUIDE.md                       # Step-by-step manual & automated verification guide
├── pytest.ini                             # pytest config (testpaths=backend/tests, pythonpath=backend)
├── backend/
│   ├── requirements.txt                   # Python runtime & test dependencies
│   ├── .env.example                       # Safe template for API keys, models & clock overrides
│   ├── sql/
│   │   ├── schema.sql                     # Core DDL: 50+ tables, views, triggers, indexes
│   │   ├── reference.sql                  # Static WH-01/WH-02, zone_type, shifts, skills, counters
│   │   └── guards.sql                     # Extra safety guards (pick commitments, HOLD view, dock/bin triggers)
│   ├── app/
│   │   ├── main.py                        # FastAPI app factory & 16 /api/* routes + SPA static mount
│   │   ├── config.py                      # Settings loader from backend/.env & process env
│   │   ├── clock.py                       # UTC / Asia/Kolkata (IST) clock & CLOCK_OVERRIDE
│   │   ├── db.py                          # SQLite connection, WAL, BEGIN IMMEDIATE, next_id, audit, FAIL_WRITE_AT
│   │   ├── domain.py                      # Deterministic bin allocation, FEFO/FIFO, shift/operating-hour math
│   │   ├── insights.py                    # INS-01..INS-10 deterministic computations & 24-entity lookup_records
│   │   ├── previews.py                    # SHA-256 preview lifecycle (prepare/approve/reject/edit) & read-back
│   │   ├── actions.py                     # 22 ActionSpec prepare/execute handlers (ACT-11..30, EXT-01, BATCH)
│   │   ├── seed.py                        # Deterministic demo/clean/test generators & 6 verify_seed() checks
│   │   ├── cli.py                         # CLI: seed, reset, worldsim (6 floor/external event commands)
│   │   └── agent/
│   │       ├── gateway.py                 # Multi-provider failover, cooldowns, retries, telemetry & sanitization
│   │       ├── tools.py                   # 13 read-only insights tools, 16 execution tools & working memory
│   │       └── graph.py                   # LangGraph coordinator/insights/execution workflow & /revise router
│   └── tests/                             # 56 offline tests across test_db, test_seed, test_insights, test_actions, test_agent, test_api
├── frontend/
│   ├── package.json                       # React 19 + Vite 6 + Lucide React
│   ├── vite.config.js                     # Vite dev proxy (/api -> http://127.0.0.1:8000)
│   ├── index.html                         # Console entry HTML
│   └── src/                               # Console components (App, ChatWorkspace, ActionPreviewGate, InsightsView, RecordsView, OutboxView, AuditView, PulseHeader, Sidebar)
├── tools/
│   ├── extract_sql.py                     # One-time SQL extraction helper from Phase 4 handoff
│   ├── inspect_audits.py                  # Inspects sys_audit & AGENT_CALL latency/error telemetry
│   └── measure_tokens.py                  # Measures prompt/tool-schema footprint & recent DB telemetry
├── sample_data/                           # Deterministic demo CSV snapshot (43 populated tables) + sample_summary.json
├── design-system/warehouse-manager-copilot/MASTER.md  # Token specification driving tokens.css
├── docs/                                  # Submitted Section 6 & Section 8 documentation suite (01..06)
└── Documents/                             # Source assignment PDFs, roadmap, Phase 4 handoff & Phase 5 blueprint drafts
```

---

## Reproducible Setup, Seed, Build & Run

> Tested on **Windows 11 / PowerShell 5.1** with **Python 3.12** and **Node.js / npm**. All commands below assume your working directory is the repository root (`warehouse-manager-copilot/`).

### 1. Configure Python Environment & Environment Variables

```powershell
# Create & activate a Python virtual environment (recommended Python 3.11+)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install backend dependencies
pip install -r backend\requirements.txt

# Create local environment file (never commit backend/.env)
Copy-Item backend\.env.example backend\.env
```

Edit `backend/.env` to supply at least one LLM credential for live chat (all **Live Insights**, **Warehouse Records**, **Mock Outbox**, **Audit Trace**, and all **56 automated tests** work completely offline without any API key):
- Primary OpenAI-compatible gateway (optional, tried first when `LLM_BASE_URL` is set): `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODELS`
- Gemini: `GEMINI_API_KEY`, `GEMINI_MODEL=gemini-3.5-flash`, `GEMINI_FALLBACK_MODEL=gemini-3.5-flash-lite`
- Groq backup: `GROQ_API_KEY`, `GROQ_MODEL=openai/gpt-oss-120b`
- Fixed-clock demo override (optional): `CLOCK_OVERRIDE=2026-12-16T09:30:00Z` (empty = real system clock, `TIMEZONE=Asia/Kolkata`)

### 2. Build Frontend Console

```powershell
Set-Location frontend
npm install
npm run build
Set-Location ..
```

This generates `frontend/dist/`, which FastAPI mounts automatically at `/`. For hot-reload frontend development against a running backend on port `8000`, run `npm run dev` inside `frontend/` (`vite.config.js` proxies `/api` to `http://127.0.0.1:8000`).

### 3. Seed & Verify Synthetic Warehouse Database

```powershell
$env:PYTHONPATH = "backend"
python -m app.cli seed --profile demo --days 21 --rng-seed 42
```

Supported CLI options (`python -m app.cli --help`):
- `seed` / `reset`: accepts `--profile demo|clean|test`, `--days 21`, `--rng-seed 42`, `--date YYYY-MM-DD`, and `--clock YYYY-MM-DDTHH:MM:SSZ`.
- Every `seed` / `reset` run prints row counts plus all 6 self-checks (`T-ROSTER`, `T-RECON`, `T-CAP`, `T-REF`, `T-DUP`, `T-COVER`).
- `worldsim`: injects external events mid-demo without manual SQL (`arrive-delivery`, `new-order`, `receive-return`, `log-hours`, `set-leave`, `complete-pick`). See [docs/03-sample-data-and-simulation.md](docs/03-sample-data-and-simulation.md).

Because `*.db` files are intentionally gitignored (`.gitignore`), a static CSV + JSON snapshot exported from `--profile demo --days 21 --rng-seed 42 --clock 2026-12-16T09:30:00Z` is also checked into [sample_data/](sample_data/) for immediate browsing.

### 4. Start the Application

```powershell
python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** in a browser. `GET /api/health` returns active server status, clock instant, and `Asia/Kolkata` business date.

### 5. Run Verification & Inspection Tools

```powershell
# Run full offline automated suite (uses pytest.ini pythonpath=backend)
python -m pytest backend\tests -v

# Optional: inspect agent prompt/schema token footprint & live DB audit telemetry
$env:PYTHONPATH = "backend"
python tools\measure_tokens.py
python tools\inspect_audits.py
```

---

## Core Engineering Guarantees (§6)

1. **Deterministic Math in Code:** LLMs never compute stock balances, zone fill %, picker efficiency rates, FEFO order, or business-date cutoffs. All numbers come from SQL views and `insights.py` / `domain.py`.
2. **Code-Enforced Approval Gate:** Execution tools only insert `PENDING` previews into `sys_preview` with canonical SHA-256 `content_hash`. Database mutations happen solely inside `POST /api/previews/{id}/approve` via `previews.decide_preview` -> `actions.ACTIONS[code].execute`. While a preview is `PENDING`, `POST /api/conversations/{id}/messages` returns HTTP `409`.
3. **Optimistic Revalidation & Idempotency:** On approval, preconditions are re-verified inside `BEGIN IMMEDIATE` before writing (`REFUSED` + refreshed preview if state changed); re-approving the same committed preview replays the saved outcome without duplicating ledger rows or notifications.
4. **Resilient Multi-Provider Gateway:** `ModelGateway` caches compiled graphs/runnables safely, supports runtime provider fallback (`openai_compat` -> `gemini` -> `groq`), strips provider-specific metadata on cross-provider handoff while preserving Gemini `thought_signature`, and keeps all non-chat UI tabs responsive when LLMs are offline.

---

## Known Limitations (§8.6 Summary)

- Single active `WH-01` fulfillment hub (`WH-02` exists only as `wms_wh2_stock` inbound transfer balance; multi-warehouse fulfillment or transfer-out from `WH-01` is out of scope).
- Outbox messaging (`EXT-01`, `ACT-30`, `D17` notices) writes to SQLite `task_outbox` rather than sending real SMTP/WhatsApp/SMS traffic, and contact emails cannot be modified via chat.
- Single-manager workspace session (no login/RBAC wall); approvals run under actor `MANAGER`.
- Automated tests verify LangGraph routing, retries, `/revise`, and provider failover via scripted/mock LLM models so CI runs offline with zero API dependency; live Gemini/Groq quality depends on external quota and latency.

For complete limitations, test evidence, architecture diagrams, and demo captures, see [docs/04-verification-and-test-results.md](docs/04-verification-and-test-results.md) and [docs/06-demo-and-known-limitations.md](docs/06-demo-and-known-limitations.md).
