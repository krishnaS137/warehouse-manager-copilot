# 01 — Requirements, Assumptions & Implementation Plan (Assignment §8.1)

**Source Baseline:** [AINSERS Warehouse Manager Copilot Fresher Assignment](../Documents/Warehouse_Manager_Copilot_Blueprint/source-documents/AINSERS_Warehouse_Manager_Copilot_Fresher_Assignment.pdf), [Phase 2 Requirements (v1.0)](../Documents/Warehouse_Manager_Copilot_Blueprint/source-documents/Warehouse%20Manager%20Copilot%20Phase%202%20Requirements%20%28v1.0%29.pdf), [Phase 4 Handoff v1.0](../Documents/message%20%284%29.txt), and implemented codebase on branch `rebuilding` (`97af21e`).

---

## 1. Problem Scope & System Boundary

**Warehouse Manager Copilot** is an AI-assisted operational copilot built for a single active fulfillment warehouse — **Facility `WH-01`** (Mumbai FMCG & grocery hub carrying **24 SKUs** across 5 categories: Dry grocery, Beverages, Household, Personal care, and perishable Packaged dairy + OTC health) — with constrained transfer-only stock support for backup facility **`WH-02`** (`wms_wh2_stock`).

- **Simulated Enterprise Modules (Single Local SQLite Store):** Four mock system domains live side-by-side inside `warehouse.db`:
  - **WMS** (`wms_*` tables + append-only `wms_movement` ledger)
  - **ERP** (`erp_*` tables: customers, daily plans, outbound orders/lines, purchase orders, reprioritisations)
  - **TMS** (`tms_*` tables: docks, external contacts, inbound deliveries, dock appointments, dispatch slots, handovers)
  - **HR** (`hr_*` tables: shifts, staff, skills, daily roster, minimum headcount, labour logs, coverage requests)
  - Supported by **Task/Ticket/Outbox (`task_*`)** and **Agent/Audit/Preview (`sys_*`)** tables (**54** application tables, **9** SQL views, **19** triggers, **25** indexes, **21** `sys_counter` sequence prefixes).
- **Mandatory Capability Footprint:**
  - All **10 read-only Insights** (`INS-01`–`INS-10`).
  - All **20 operational Actions** (`ACT-11`–`ACT-30`).
  - Two implemented engineering extensions: **`EXT-01`** (outbound supplier/carrier message via mock outbox, sharing the approval gate) and **`BATCH`** (atomic multi-action composite preview).

---

## 2. Standing Operating Assumptions

| Area | Implemented Assumption & Rule Source |
| :--- | :--- |
| **Timezone & Clock (`D1`)** | Timestamps are stored in ISO-8601 UTC (`...Z`), while business dates (`business_date()`), operating windows (`06:00–22:00 IST`), and shift checks evaluate in **`Asia/Kolkata`** (`TIMEZONE=Asia/Kolkata`). `Clock` accepts an explicit instant or `CLOCK_OVERRIDE`; tests inject fixed deterministic clocks. |
| **Operating Hours & Shifts (`D10`, `D18`, `D25`, `D32`)** | Warehouse operating hours are `06:00–22:00 IST`. Two shifts run daily: **`MORNING`** (`06:00–14:00`, `7.0` productive hours) and **`EVENING`** (`14:00–22:00`, `7.0` productive hours). Workforce size is **10 staff** (5 per shift, up from 8 in Phase 2 per `D25`). Every staff member holds exactly **1 primary skill** (`ux_one_primary_skill`, carrying the `7.0h` capacity budget in `INS-09`) plus up to 3 secondary skills (`9` skill codes total: `RECEIVING`, `FORKLIFT`, `PICKING`, `PACKING`, `LOADING`, `QC`, `RETURNS`, `COUNTING`, `SUPERVISION`). |
| **Warehouse Transfer Boundary (`D6`, `D30`)** | Actions operate strictly within `WH-01`, except `ACT-20` supporting `BIN_TO_BIN` (`WH-01 <-> WH-01`), `TO_WH02` (`WH-01 -> WH-02`), and `FROM_WH02` (`WH-02 -> WH-01`). `WH-02 <-> WH-02` or out-of-scope warehouses (`WH-03`) are refused (`D6`, `AC-10`). Perishable SKUs cannot be transferred from `WH-02` without batch expiry data (`D30`). |
| **Two-Phase Option B Execution (`D3`, `D22`, `D24`)** | Preparing/approving tasks (`ACT-12`, `ACT-15`, `ACT-16`, `ACT-21`, `ACT-23`, `ACT-24`, `ACT-26`) or stock control requests (`ACT-18`, `ACT-19`, `ACT-20`) **never** alters stock quantities immediately. Physical stock moves only on `ACT-29 CLOSE` ("simulated floor confirmation") or on `ACT-25` shipment handover (which deducts exact `wms_pick_commitment` quantities). |
| **Fictional Data & Mock Outbox (`NFR-12`)** | All SKUs (`SKU-1001`–`SKU-1024`), staff (`EMP-01`–`EMP-10`), customers (`CUS-01`–`CUS-10`), suppliers (`SUP-01`–`SUP-06`), and carriers (`CAR-01`–`CAR-04`) are fictional. `ACT-30` and `EXT-01` write to `task_outbox` (`SENT`) with zero external SMTP/messaging calls; contact email addresses cannot be created or mutated from chat. |
| **Access Model** | Single local manager operator session (`MANAGER` actor on approvals/audits); multi-user login/RBAC is out of scope for this assessment prototype. |

---

## 3. Master Decision Log (`D1`–`D34` & Implementation Refinements)

### 3.1 Locked Phase 2 -> Phase 4 Domain & System Decisions

| ID | Summary of Rule & Implemented Behavior |
| :--- | :--- |
| **D1** | Real clock in `Asia/Kolkata`, no hardcoded demo dates in runtime logic; seed generator builds date-relative history; tests inject fixed `Clock`. |
| **D2** | `usable = on_hand - (expired + quarantined + damaged + return_pending + hold)`. `available = usable - reserved`. SKU is low when `available <= 0` or `available < min_level`. |
| **D3** | Option B: creating records never mutates stock (`wms_stock`). Stock changes only on `ACT-29 CLOSE` or `ACT-25` handover. |
| **D4** | Previews do not auto-expire on a wall timer; manager approval re-validates all rules inside `BEGIN IMMEDIATE`, refuses stale previews (`REFUSED` + fresh preview), and binds approval to SHA-256 `content_hash`. Pending previews survive restarts in SQLite. |
| **D5** | Rejecting a preview mutates zero business tables; writes only `REJECTED` status in `sys_preview` and an audit entry in `sys_audit`. |
| **D6** | Allowed transfers: `WH-01` bin-to-bin, `WH-01 -> WH-02`, `WH-02 -> WH-01`. Transfers lacking a `WH-01` endpoint are refused. |
| **D7** | Thresholds (`sys_setting`): `near_full_pct = 85`, `ageing_days = 60`, `slow_days = 14`, `near_expiry_days = 30`, `order_risk_hours = 4`, `recount_pct = 10`, `warn_util_pct = 85`. |
| **D8** | Sellable zone fullness counts only `PICK` and `RESERVE` zones; held/ancillary zones (`QTN`, `DMG`, `HLD`, `RET`, `STG`) report separately in `held_zones`. |
| **D9** | Off-shift, on-leave, not-scheduled, or lacking-skill staff assignments are blocked in code; overloaded staff (`workload_hours >= capacity_hours`) emits a non-blocking warning. |
| **D10** | Shifts `06–14` & `14–22` (`7.0h` productive); 10 staff; 9 operational skills verified in code. |
| **D11** | Standard hourly rates convert work units (cases/units/tasks) into `workload_hours` (`hr_labour_log`, `INS-09`). |
| **D12** | Strict one-SKU-per-bin rule (`trg_stock_sku_bin` + `trg_stock_sku_bin_upd`), multiple batches (`batch_id`) of the same SKU allowed per bin. |
| **D13** | All 4 mock modules (WMS, ERP, TMS, HR) share one ACID SQLite transaction boundary (`BEGIN IMMEDIATE`). |
| **D14** | Conversation memory retains recent turns (`sys_turn`) plus persistent structured `sys_working_memory` (`displayed_lists`, `focus`, `recent_refs`) for ordinals ("first one") and follow-ups. |
| **D15** | Standardized sequential entity IDs (`sys_counter`): `TSK-`, `PRV-`, `AUD-`, `MSG-`, `MOV-`, `SO-`, `PO-`, `DLV-`, `APT-`, `DSP-`, `HOV-`, `CNT-`, `DSC-`, `ADJ-`, `QDR-`, `TRF-`, `RTN-`, `COV-`, `TKT-`, `RPR-`, `PKC-`. |
| **D16** | Proactive recommendations remain non-blocking text/suggestions; no DB write runs without explicit preview + manager approval (`REC-1`–`REC-6`). |
| **D17** | Notification discipline: `task_outbox` messages emit only when someone must act or know (`ACT-12`, `ACT-13`, `ACT-14`, `ACT-15`, `ACT-16`, `ACT-17`, `ACT-21`, `ACT-22` when picker assigned, `ACT-23`, `ACT-24`, `ACT-26`, `ACT-27`, `ACT-28`, `ACT-29` escalation, `ACT-30`, `EXT-01`). Plain `ACT-29 CLOSE`, `ACT-11`, `ACT-25`, rejected previews, and read-only queries emit zero notifications. Multi-item `ACT-16` bundles into 1 grouped `ASSIGNEE_NOTICE`. |
| **D18** | Operating hours strictly `06:00–22:00 IST`. |
| **D19** | Hybrid putaway destination slotting (`domain.allocate_sellable_dest_bins`): home pick bin first -> same-SKU reserve bin -> empty reserve bin. |
| **D20** | Any non-zero cycle-count variance creates a discrepancy; variance magnitude `>= 10%` (`recount_pct`) recommends `ACT-17` recount before `ACT-18` adjustment. |
| **D21** | `ACT-11` supports `reschedule=True` (cancels previous `BOOKED` appointment and inserts new slot in one atomic write). |
| **D22** | `ACT-29 CLOSE` is its own approved action representing simulated floor confirmation; every resulting stock move writes to `wms_movement`. |
| **D23** | `EXT-01` models external supplier/carrier outreach using `task_outbox` behind the identical preview gate and daily dedup key (`dup_key`). |
| **D24** | Completion paths: unload creates receipt + staged batch; outbound pick/pack/load tasks advance order status (`PICKING -> PICKED -> PACKING -> PACKED -> LOADED`) with `wms_pick_commitment` protection; `ACT-25` handover deducts committed physical stock and frees reservations. |
| **D25** | Staff expanded from 8 to 10 (5 `MORNING`, 5 `EVENING`) so weekly-off rotations never understaff a baseline clean shift. |
| **D26** | Stock status is derived from zone type + batch expiry + inspection status (`v_stock_detail`) rather than a mutable status column. |
| **D27** | `wms_stock` holds current balances initialized alongside an `OPENING` ledger row in `wms_movement` so `T-RECON` holds from day 1. |
| **D28** | Stock reservations derive dynamically from open `erp_order_line` quantities on un-dispatched/un-cancelled orders (`v_reserved`), avoiding drift-prone reservation tables. |
| **D29** | Zone codes **`RET`** (Returns) and **`HLD`** (Discrepancy Hold) chosen to avoid colliding with prefixes `RTN-` and `DSC-`. |
| **D30** | Perishable SKUs cannot transfer `WH-02 -> WH-01` because `wms_wh2_stock` tracks aggregate non-batched SKU qty with no expiry date; non-perishables create a new lot batch on receipt. |
| **D31** | `demo`, `clean`, and `test` seed profiles only vary generator parameters and ordinary pinned rows; runtime business code never switches behavior by profile name. `worldsim` CLI injects external events. |
| **D32** | Schema enforces 1 primary skill per worker (`ux_one_primary_skill`); generator assigns up to 3 additional skills. |
| **D33** | Seeded perishable batches carry 60–180 days remaining shelf life at receipt (aside from explicit near-expiry/expired `demo` pins). |
| **D34** | `wms_bin.min_units` (defaulting to 25% of `capacity_units`) defines pick-bin replenishment threshold (`INS-04`). |

### 3.2 Phase 5 Blueprint & Implementation Rebuild Refinements

Recorded across [08-decision-log.md](../Documents/Warehouse_Manager_Copilot_Blueprint/blueprint/08-decision-log.md) and branch `rebuilding` commits (`7d0749c`..`97af21e`):

1. **Modular Monolith + FastAPI/React Split:** Replaced earlier conceptual micro-adapters and Streamlit prototypes with a typed Python monolith (`backend/app/*.py`) serving FastAPI (`/api/*`) + built React 19 SPA (`frontend/dist`) on a single origin (`127.0.0.1:8000`).
2. **Pick Commitments & Perishable/QC Safety (`guards.sql`):** Added `wms_pick_commitment` (preventing competing orders from claiming already-picked physical stock before dispatch handover), `wms_adjustment_line` (supporting deterministic multi-batch adjustments), and `v_stock_detail` `HOLD` classification whenever a batch fails `QUALITY_INSPECTION` (`FAIL`) or a perishable batch lacks `expiry_date`.
3. **Natural-Language Preview Revision (`/revise`) + Direct JSON Edit (`/edit`):** In addition to `/api/previews/{id}/edit` (JSON payload patch), the React UI (`ActionPreviewGate`) exposes **"Edit Proposal"** -> **"Tell the Copilot What to Change (or Ask for Options)"** (`POST /api/previews/{id}/revise`), using `PreviewEditDecision` (`mode="revise" | "suggest"`) to either generate a `SUPERSEDED` preview or pause back to chat with live eligible staff/record alternatives.
4. **`BATCH` Composite Previews & Multi-Item `ACT-16`:** Added `BATCH` (`actions.py`) to wrap multiple validated actions into one atomic transaction & preview card, alongside `AC-12` multi-item replenishment inside `ACT-16` with 1 grouped `ASSIGNEE_NOTICE`.
5. **Runtime `sys_clock` Alignment & Evening Due-Time Clamping:** `apply_clock(conn, clock)` synchronizes SQLite views (like `v_stock_detail` expiry comparison) to the active request clock; `_default_due()` clamps omitted due times to `21:59 IST` during late-evening shifts or `08:00 IST` next operating day so late prompts avoid spurious `outside_hours` errors.
6. **Multi-Provider `ModelGateway` & Latency Controls:** Supports optional local/custom OpenAI-compatible gateway (`LLM_BASE_URL` / `LLM_MODELS`), Gemini (`gemini-3.5-flash` / `gemini-3.5-flash-lite`), and Groq (`openai/gpt-oss-120b`), with fast deterministic routing for standalone insight queries (`ENABLE_FAST_ROUTER=true`), compact tool outputs (`COMPACT_TOOL_OUTPUTS=true`), cross-provider message sanitization preserving Gemini `thought_signature`, and cooldown failover on `429`/`503`/empty/schema errors.

---

## 4. Behavioral Contracts (`IC`, `AC`, `REC`) & Requirements Traceability

### 4.1 Insights Contracts (`IC-1`–`IC-6`)
- **`IC-1` Code computes every figure:** Insights tools (`insights.py`) execute pure SQL + Python math; models only summarize returned values.
- **`IC-2` Grounded metadata:** Every insight returns a standard envelope (`status`, `capability`, `as_of`, `business_date`, `period`, `items`, `metrics`, `missing_data`, `recommendations`).
- **`IC-3` Actionable recommendations:** Returns 1–3 structured `REC-*` suggestions pointing to `ACT-*` codes with open-work deduplication (`REC-1`–`REC-6`).
- **`IC-4` Honest empty & missing states:** Clean shifts report `status="empty"` with rule explanation rather than inventing issues; missing daily plans, unknown expiries, missing ETAs, or 0 picking hours emit `missing_data` explicitly instead of estimating.
- **`IC-5` Read-only Insights Agent:** `_insights_node` binds only `insights_tools` (13 read-only functions; zero write or `prepare_*` tools).
- **`IC-6` Follow-up consistency:** `_format_context_block` and `tool_get_conversation_lists` preserve displayed lists, focus entity, and period filters across turns.

### 4.2 Action Contracts (`AC-1`–`AC-13`) & `REC-1`–`REC-6`
- **`AC-1` Combined clarification:** Missing required inputs request all missing fields in one concise turn (`_needs(...)`); unambiguous omissions auto-resolve deterministically from DB.
- **`AC-2` Deterministic code validation:** Dates/times (`resolve_date_input` / `resolve_datetime_input`), stock eligibility (`eligible_stock_rows`), staff shift/leave/skills (`resolve_staff_candidates`), bin room (`bin_free_room`), and dock slots (`validate_operating_slot`) are validated in Python/SQL.
- **`AC-3` Preview with warnings:** Every prepared write produces humanized `display_fields`, plain-English `summary`, `effects`, and non-blocking `warnings` (e.g., overloaded staff, partial pick shortage).
- **`AC-4` Bound human approval:** `sys_preview` persists `payload_json`, SHA-256 `content_hash`, and `status='PENDING'` (`ux_preview_one_pending`). Models cannot invoke `decide_preview`; only `MANAGER` UI POST `/approve` with matching `expected_content_hash` executes writes after transactional re-validation.
- **`AC-5` Atomic write & read-back:** Inside `with transaction(conn):` (`BEGIN IMMEDIATE`), `execute()` commits changes, `read_back_entity()` re-queries persisted DB state, and `result_ref` returns to the manager.
- **`AC-6` Rejection hygiene:** Rejecting sets `sys_preview.status='REJECTED'` and logs `REJECTED` in `sys_audit` without touching business tables.
- **`AC-7` Duplicate protection:** Partial unique indexes (`ux_task_open_target`, `ux_trf_open`, `ux_adj_open`, `ux_qdr_open`, `ux_count_open`, `ux_dsc_open`, `ux_ticket_open`, `ux_apt_one_booked`, `ux_slot_one_booked`, `ux_cov_open`) and `task_outbox.dup_key` prevent double creation and surface the existing reference ID.
- **`AC-8` Honest failure reporting:** `FAIL_WRITE_AT` or SQL/runtime errors roll back the transaction atomically, log `WRITE_FAILED` to `sys_audit`, and never claim success.
- **`AC-9` Full correlation logging:** Every turn, preview, tool call, agent call (`provider`, `model`, `outcome`, `duration_ms`, token usage), approval, refusal, and write links via `correlation_id` in `sys_audit`.
- **`AC-10` Scope guard:** Refuses out-of-scope warehouses (`WH-03+`), general `WH-02` operations beyond transfer endpoints, and contact-email edits from chat.
- **`AC-11` Notification rules (`D17`):** Exact recipient and suppression rules enforced in `actions.py`.
- **`AC-12` Multi-item preview:** Batch replenishment and `BATCH` combine items into a single preview card.
- **`AC-13` Option B completion:** `ACT-29 CLOSE` obeys identical preview/re-validation/FEFO/capacity rules.
- **`REC-1`–`REC-6`:** Proactive recommendations never auto-prepare unrequested previews (`REC-6`), cap suggestions at 3 (`REC-2`), and suppress actions on targets with existing open work (`INS-10` excludes `ACT-12` when an unloading task is already open).

### 4.3 Baseline Coverage Summary
- **Insights:** `INS-01`–`INS-10` (all 10 verified across `demo`, `clean`, and `test` profiles).
- **Actions:** `ACT-11`–`ACT-30`, `EXT-01`, and `BATCH` (**22** registered handlers in `ACTIONS`).
- **User Journeys:** `UJ-01`–`UJ-31` (full traceability in [docs/04-verification-and-test-results.md](04-verification-and-test-results.md) and [TESTING_GUIDE.md](../TESTING_GUIDE.md)).
- **Non-Functional Requirements:** `NFR-1`–`NFR-13` (determinism, IST live/injected clock, 21-day synthetic data, restart persistence, secrets hygiene, free-tier resilience, audit correlation, web UI, reproducible setup, comprehensive offline test suite, approval safety, fictional privacy, `T-RECON` ledger integrity).

---

## 5. Implemented Project Structure & Build Evolution

Rather than the multi-folder service split envisioned in early drafts, the `rebuilding` implementation consolidates everything cleanly by responsibility:

| Module / Directory | Responsibility |
| :--- | :--- |
| `backend/sql/` (`schema.sql`, `reference.sql`, `guards.sql`) | Canonical SQLite schema (54 tables, 9 views, 19 triggers, 25 indexes, static reference catalog, and extra safety guards). |
| `backend/app/config.py`, `clock.py`, `db.py` | Environment parsing, UTC/IST `Clock`, WAL transactions (`BEGIN IMMEDIATE`), sequential counters (`next_id`), append-only audit (`audit`), failure injection (`maybe_fail`). |
| `backend/app/domain.py` | Pure domain calculations: natural date/time parsing, operating-window validation, FEFO/FIFO lot allocation, pick commitments, `D19` slotting, staff qualification/shift filtering, atomic `apply_stock_move`. |
| `backend/app/insights.py` | Deterministic `INS-01`–`INS-10` implementations + `lookup_records` across 24 entity types + `REC` synthesis. |
| `backend/app/previews.py` & `actions.py` | Preview persistence, canonical hashing, `/approve`/`/reject`/`/edit` state machine, read-back verification, and all 22 `ACTIONS` handlers. |
| `backend/app/agent/` (`gateway.py`, `tools.py`, `graph.py`) | Resilient multi-provider LLM client, strict role-split toolsets (`13` insights tools, `16` execution tools), SQLite checkpointer graph, fast read-only router, `/revise` loop, ID scrubbing. |
| `backend/app/main.py`, `seed.py`, `cli.py` | FastAPI HTTP service (16 `/api/*` endpoints + SPA static host), deterministic synthetic seeder (`demo`/`clean`/`test` + 6 self-checks), `worldsim` CLI. |
| `frontend/src/` | React 19 + Vite 6 operations console styled with `styles/tokens.css` & `styles.css`. |
| `backend/tests/` & `tools/` | **56** deterministic offline tests plus SQL extraction, audit inspection, and token telemetry tools. |
