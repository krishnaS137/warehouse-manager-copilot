# 02 — Architecture, Workflows & Contracts (Assignment §6 & §8.2)

This document details the runtime architecture, agent role boundaries, deterministic safety mechanisms, database schema, tool interfaces, action registry (`22` handlers), HTTP API (`16` endpoints), and React operations console implemented on branch `rebuilding`.

---

## 1. System Context & Container Architecture

Warehouse Manager Copilot is structured as a **single-origin modular monolith** so local deployment needs only one Python server process (`uvicorn`) and one ACID SQLite database (`warehouse.db`), plus a SQLite LangGraph checkpoint store (`checkpoints.db`).

```mermaid
flowchart TB
    Manager["Warehouse Manager (Browser / Console)"]
    LLM["External or Local LLMs (LLM_BASE_URL, Gemini, Groq)"]

    subgraph Monolith["Single-Origin Server (FastAPI + Uvicorn 127.0.0.1:8000)"]
        UI["Static React 19 SPA (frontend/dist)"]
        API["FastAPI REST Layer (/api/* - 16 endpoints)"]
        Clock["Clock & Settings (Asia/Kolkata IST, CLOCK_OVERRIDE)"]

        subgraph Agents["LangGraph + ModelGateway (backend/app/agent/)"]
            Coord["Coordinator Node (CoordinatorDecision)"]
            InsAgent["Insights Specialist (13 read-only tools)"]
            ExecAgent["Execution Specialist (16 read + prepare tools)"]
            Revise["Preview Revision Router (/revise -> PreviewEditDecision)"]
            GW["ModelGateway (Fallback, Cooldown, Usage, Sanitizer)"]
        end

        subgraph Core["Deterministic Business & Safety Core (backend/app/)"]
            InsMod["insights.py (INS-01..INS-10 + lookup_records)"]
            DomMod["domain.py (FEFO/FIFO, D19 Slotting, Shift/Slot Math)"]
            PrvMod["previews.py (SHA-256 Gate, 409 Lock, Revalidation, Read-Back)"]
            ActMod["actions.py (22 ACTIONS: ACT-11..30, EXT-01, BATCH)"]
        end

        subgraph Storage["Local SQLite Storage (WAL + Foreign Keys ON + BEGIN IMMEDIATE)"]
            DB["warehouse.db (54 tables, 9 views, 19 triggers: WMS / ERP / TMS / HR / Task / Sys)"]
            Ckpt["checkpoints.db (LangGraph SqliteSaver thread checkpoints)"]
        end
    end

    Manager -->|"HTTP / JSON + Static Assets"| UI
    UI --> API
    API --> Clock
    API --> Agents
    API --> InsMod
    API --> PrvMod
    Coord --> GW
    InsAgent --> GW
    ExecAgent --> GW
    Revise --> GW
    GW -->|"Structured Output & Tool Calls"| LLM
    InsAgent -->|"Read-only Queries"| InsMod
    ExecAgent -->|"Lookup + Prepare Only"| DomMod
    ExecAgent -->|"Insert PENDING Preview Only"| PrvMod
    PrvMod -->|"On Manager POST /approve Only"| ActMod
    ActMod --> DomMod
    InsMod --> DB
    DomMod --> DB
    PrvMod --> DB
    ActMod --> DB
    Agents --> Ckpt
```

### Simulated Multi-Module Separation (`D13`)

Although stored in one SQLite database for transactional atomicity (`BEGIN IMMEDIATE`), tables preserve strict logical ownership across four simulated enterprise systems:
- **WMS:** Bins, zones, SKUs, batches, current stock (`wms_stock`), immutable movements (`wms_movement`), cycle counts, discrepancies, adjustments (`wms_adjustment_request`, `wms_adjustment_line`), quarantine/disposal, transfers, pick commitments (`wms_pick_commitment`), pick lines, returns, equipment, and `WH-02` backup stock.
- **ERP:** Customers, daily plan targets (`erp_daily_plan`), purchase orders, outbound orders & lines, and order reprioritisations (`erp_reprioritisation`).
- **TMS:** Docks, external contacts (`tms_contact`), inbound deliveries & lines, dock appointments (`tms_appointment`), dispatch slots (`tms_dispatch_slot`), and shipment handovers (`tms_handover`).
- **HR:** Shifts, staff, skills (`hr_staff_skill`), daily roster (`hr_roster`), minimum headcount requirements, labour logs, and overtime coverage requests (`hr_coverage_request`).

---

## 2. Multi-Agent Design & Role Boundaries

| Agent / Component | Allowed Scope | Tool Access | Write Capability | Key Guardrails |
| :--- | :--- | :--- | :--- | :--- |
| **Coordinator (`_coordinator_node`)** | Intent classification, scope selection, direct `clarify` / `refuse` handling | None (`with_structured_output(CoordinatorDecision)`) | None | Optional `_try_fast_insight_route` skips LLM call for unambiguous standalone read queries (`<= 140` chars, no blocked action tokens). Out-of-scope (`WH-03`, off-topic, chat email changes) and bypass asks route to `refuse`. |
| **Insights Specialist (`_insights_node`)** | Answering `INS-01`–`INS-10` questions, follow-ups, record/staff discovery | `insights_tools` (`13` read-only tools) | **Zero (`IC-5`)** | Only computes via Python/SQL functions; records displayed lists into `sys_working_memory` for ordinal follow-ups ("the first one"). Recommends `1–3` next `ACT` steps cleanly in prose. |
| **Execution Specialist (`_execution_node`)** | Clarifying missing fields, resolving DB entities, building action drafts | `execution_tools` (`16` tools, scoped dynamically by `select_execution_tools`) | **Preview creation (`PENDING`) only (`AC-4`)** | Stops immediately when `prepare_*` returns `status="ready"` (`stop_on_preview`), returning an actionable `ActionPreviewGate` card without touching operational tables. |
| **Preview Revision Router (`run_preview_revision_turn`)** | Interpreting **"Edit Proposal"** prompts on a `PENDING` preview | Router (`PreviewEditDecision`); `suggest` binds `insights_tools + tool_resolve_staff`; `revise` binds `execution_tools` | Only creates `SUPERSEDED` chain (`PRV-N -> PRV-N+1`) or pauses (`REJECTED`) to chat | Preserves unmodified fields; never directly approves or executes DB mutations. |

### LangGraph Execution Topology

```mermaid
flowchart TD
    StartNode(["START"]) --> LockCheck{"Pending Preview Exists in sys_preview?"}
    LockCheck -->|"Yes"| Return409["Return HTTP 409 / waiting_approval (Chat Locked)"]
    LockCheck -->|"No"| FastCheck{"ENABLE_FAST_ROUTER & Clean Read Query?"}
    FastCheck -->|"Yes"| InsNode["insights Node (13 Read-Only Tools)"]
    FastCheck -->|"No"| CoordNode["coordinator Node (CoordinatorDecision)"]
    CoordNode -->|"route = insights"| InsNode
    CoordNode -->|"route = insights_then_execution"| InsNode
    CoordNode -->|"route = execution"| ExecNode["execution Node (Scoped Prepare Tools)"]
    CoordNode -->|"route = clarify / refuse"| EndNode(["END + Scrub IDs + Save sys_turn"])
    InsNode -->|"route = insights_then_execution"| ExecNode
    InsNode -->|"route = insights"| EndNode
    ExecNode --> EndNode
```

- **State Reset Hygiene:** At the start of every `run_chat_turn`, `copilot` explicitly resets `insights_summary = ""`, `execution_summary = ""`, `final_reply = ""`, and `preview = None` so `SqliteSaver` never leaks an earlier turn's insight summary into subsequent action replies (`test_per_turn_insights_summary_reset_on_execution_followup`).
- **Execution Tool Pruning (`select_execution_tools`):** Reduces schema token overhead per step (`~1,273`–`~2,968` tokens) by scoping tools according to `execution_scope` (`inbound`, `outbound`, `stock`, `workforce_ticket`, `comms`, `all`), while preserving read helpers and `prepare_batch_actions` for composite requests.
- **ID Scrubbing (`_scrub_ids_for_chat`):** Conversational text has noisy raw database IDs (`EMP-09`, `SKU-1008`, `CUS-01`) translated into human product/staff/customer names before returning to the manager, while actionable references and previews keep full canonical tracking refs.

---

## 3. Approval Gate, State Machine & End-to-End Workflows (§6)

### Preview Lifecycle State Machine (`previews.py`)

```mermaid
stateDiagram-v2
    [*] --> PENDING: prepare_* calls prepare_preview() (1 PENDING max per conversation)
    PENDING --> PENDING: Re-check / HTTP 409 blocks new chat messages
    PENDING --> SUPERSEDED: POST /revise or /edit creates new PRV-* with new content_hash
    SUPERSEDED --> [*]: Replaced by new PENDING preview
    PENDING --> REJECTED: POST /reject or /revise suggest pause (sys_audit REJECTED only)
    PENDING --> REFUSED: POST /approve fails in-transaction revalidation (returns fresh_preview if resolvable)
    PENDING --> WRITE_FAILED: Execution exception / FAIL_WRITE_AT (transaction rolled back, WRITE_FAILED audited)
    PENDING --> APPROVED: POST /approve passes hash match + revalidation + execute() + read_back_entity()
    APPROVED --> APPROVED: Replay POST /approve (idempotent: replayed=true, saved result_ref)
```

### End-to-End Insights-to-Action Sequence (§6 Workflow)

```mermaid
sequenceDiagram
    actor Manager
    participant UI as React Console
    participant API as FastAPI (/api/*)
    participant Graph as LangGraph + ModelGateway
    participant Domain as domain.py + insights.py
    participant Gate as previews.py + actions.py
    participant DB as SQLite (warehouse.db)

    Manager->>UI: 1. Ask "Which picking bins are low on stock?"
    UI->>API: POST /api/conversations/{id}/messages
    API->>Graph: run_chat_turn()
    Graph->>Domain: _try_fast_insight_route -> tool_inventory_and_bins(low_only=True)
    Domain->>DB: SELECT from v_pick_bin_status, v_sku_stock
    DB-->>Domain: Deterministic bin gaps + reserve stock
    Domain-->>Graph: Envelope + recorded list in working memory
    Graph-->>API: route="insights", reply text, preview=null
    API-->>UI: 200 OK (Chat summary rendered)

    Manager->>UI: 2. "Assign replenishment for Instant Coffee 100 g to Ravi Chauhan"
    UI->>API: POST /api/conversations/{id}/messages
    API->>Graph: coordinator(execution/stock) -> execution(prepare_warehouse_task ACT-16)
    Graph->>Gate: prepare_preview(ACT-16)
    Gate->>Domain: Validate SKU, PCK-A-08 free room, RSV-A-08 FEFO batches, EMP-09 shift/FORKLIFT
    Gate->>DB: INSERT sys_preview (PENDING + SHA-256 content_hash) + sys_audit (PREVIEW)
    Gate-->>UI: 200 OK (waiting_approval + ActionPreviewGate card; composer locked)

    Manager->>UI: 3. Click "Edit Proposal" -> "Make it 30 units" -> "Apply or Ask"
    UI->>API: POST /api/previews/{id}/revise (instruction + expected_content_hash)
    API->>Graph: PreviewEditDecision(mode="revise") -> prepare_warehouse_task(qty=30)
    Graph->>DB: UPDATE old PRV-1 SUPERSEDED + INSERT PRV-2 PENDING
    API-->>UI: 200 OK (Updated PRV-2 card)

    Manager->>UI: 4. Click "Approve & Execute"
    UI->>API: POST /api/previews/PRV-000002/approve (expected_content_hash)
    API->>Gate: decide_preview(approve) inside BEGIN IMMEDIATE
    Gate->>Gate: Re-run ACTIONS["ACT-16"].prepare() against live DB
    Gate->>DB: INSERT task_task (TSK-*) + task_line (exact batches) + task_outbox (MSG-*) + sys_audit (APPROVED, WRITE_OK)
    Gate->>DB: read_back_entity(TSK-*) verification
    Gate-->>UI: 200 OK (committed, result_ref=TSK-*)
    UI->>API: GET /api/pulse (refreshes top KPI strip)
```

---

## 4. Database Architecture (`backend/sql/`)

The SQLite layer loads three SQL files in sequence via `db.init_db()`:
1. [`backend/sql/schema.sql`](../backend/sql/schema.sql) — Core domain tables, views, audit/movement triggers, and unique indexes.
2. [`backend/sql/reference.sql`](../backend/sql/reference.sql) — Static facilities (`WH-01`, `WH-02`), zone types (`8`), shifts (`MORNING`, `EVENING`), skills (`9`), task types (`9`), `sys_setting` (`15`), `sys_clock`, and `sys_counter` sequences (`20` + `PKC`).
3. [`backend/sql/guards.sql`](../backend/sql/guards.sql) — Extra integrity tables (`wms_pick_commitment`, `wms_adjustment_line`), `PKC` counter, hardened `v_stock_detail` (`HOLD` on `QC FAIL` or missing perishable expiry), `trg_stock_sku_bin_upd`, and dock immutability/no-revive triggers (`trg_apt_*`, `trg_slot_*`).

### Entity-Relationship Overview

```mermaid
erDiagram
    WMS_WAREHOUSE ||--o{ WMS_ZONE : contains
    WMS_ZONE ||--o{ WMS_BIN : contains
    WMS_SKU ||--o{ WMS_BATCH : has
    WMS_SKU ||--o{ WMS_BIN : home_bin
    WMS_BATCH ||--o{ WMS_STOCK : stored_in
    WMS_BIN ||--o{ WMS_STOCK : holds
    WMS_SKU ||--o{ WMS_MOVEMENT : ledger_entries
    ERP_CUSTOMER ||--o{ ERP_ORDER : places
    ERP_ORDER ||--o{ ERP_ORDER_LINE : contains
    ERP_ORDER ||--o{ WMS_PICK_COMMITMENT : locks_batches
    TMS_DOCK ||--o{ TMS_APPOINTMENT : inbound_slots
    TMS_DOCK ||--o{ TMS_DISPATCH_SLOT : outbound_slots
    TMS_DELIVERY ||--o{ TMS_APPOINTMENT : booked_at
    HR_SHIFT ||--o{ HR_STAFF : shift_home
    HR_STAFF ||--o{ HR_STAFF_SKILL : certified
    HR_STAFF ||--o{ TASK_TASK : owns
    SYS_CONVERSATION ||--o{ SYS_TURN : transcript
    SYS_CONVERSATION ||--o{ SYS_PREVIEW : gates_writes
```

### Complete SQLite Object Inventory

- **54 Application Tables (+ `sqlite_sequence`):**
  - *ERP (6):* `erp_customer`, `erp_daily_plan`, `erp_order`, `erp_order_line`, `erp_purchase_order`, `erp_reprioritisation`
  - *HR (8):* `hr_coverage_request`, `hr_labour_log`, `hr_min_headcount`, `hr_roster`, `hr_shift`, `hr_skill`, `hr_staff`, `hr_staff_skill`
  - *TMS (7):* `tms_appointment`, `tms_contact`, `tms_delivery`, `tms_delivery_line`, `tms_dispatch_slot`, `tms_dock`, `tms_handover`
  - *WMS (18):* `wms_adjustment_line`, `wms_adjustment_request`, `wms_batch`, `wms_bin`, `wms_count`, `wms_discrepancy`, `wms_disposal_request`, `wms_equipment`, `wms_movement`, `wms_pick_commitment`, `wms_pick_line`, `wms_return`, `wms_sku`, `wms_stock`, `wms_transfer_request`, `wms_warehouse`, `wms_wh2_stock`, `wms_zone`, `wms_zone_type` *(19 `wms_*` tables total)*
  - *Task/Workflow (6):* `task_history`, `task_line`, `task_outbox`, `task_task`, `task_ticket`, `task_type_ref`
  - *System/Agent (8):* `sys_audit`, `sys_clock`, `sys_conversation`, `sys_counter`, `sys_preview`, `sys_setting`, `sys_turn`, `sys_working_memory`
- **9 Views:** `v_bin_load`, `v_commitment`, `v_ledger_balance`, `v_pick_bin_status`, `v_reserved`, `v_shift_skill_staff`, `v_sku_stock`, `v_stock_detail`, `v_zone_fill`.
- **19 Triggers:** Append-only enforcement (`trg_audit_ro_u/d`, `trg_hist_ro_u/d`, `trg_mov_ro_u/d`), bin/capacity integrity (`trg_stock_cap_ins`, `trg_stock_cap_upd`, `trg_stock_key_immutable`, `trg_stock_sku_bin`, `trg_stock_sku_bin_upd`), dock appointment safety (`trg_apt_clash`, `trg_apt_dock_dir`, `trg_apt_no_move`, `trg_apt_no_revive`), and dispatch slot safety (`trg_slot_clash`, `trg_slot_dock_dir`, `trg_slot_no_move`, `trg_slot_no_revive`).
- **25 Indexes:** `12` query indexes (`ix_*`) and `13` partial unique duplicate-prevention indexes (`ux_adj_open`, `ux_apt_one_booked`, `ux_count_open`, `ux_cov_open`, `ux_dsc_open`, `ux_home_bin`, `ux_one_primary_skill`, `ux_preview_one_pending`, `ux_qdr_open`, `ux_slot_one_booked`, `ux_task_open_target`, `ux_ticket_open`, `ux_trf_open`).
- **21 `sys_counter` Prefixes:** `ADJ`, `APT`, `AUD`, `CNT`, `COV`, `DLV`, `DSC`, `DSP`, `HOV`, `MOV`, `MSG`, `PKC`, `PO`, `PRV`, `QDR`, `RPR`, `RTN`, `SO`, `TKT`, `TRF`, `TSK`.

---

## 5. Agent Tool Contracts (`backend/app/agent/tools.py`)

### 5.1 Insights Agent Read-Only Toolset (`13` Tools)

| Tool Name | Arguments | Grounding / Behavior |
| :--- | :--- | :--- |
| `tool_inbound_deliveries` | `target_date`, `status_filter` | Computes `INS-01` due/overdue inbound deliveries (`NOT_ARRIVED` vs `ARRIVED_WAITING`), missing ETAs, docks, and open unload tasks. |
| `tool_daily_plan_comparison` | `target_date` | Computes `INS-02` receiving & dispatch actuals vs. `erp_daily_plan` (defaults to yesterday IST). |
| `tool_outbound_orders` | `horizon_hours`, `at_risk_only` | Computes `INS-03` orders at risk inside cutoff horizon (`<= 4h`), provisional stock shortfalls (respecting commitments), and missing slots/pick tasks. |
| `tool_inventory_and_bins` | `sku_id`, `low_only` | Computes `INS-04` SKU `on_hand`/`usable`/`held`/`reserved`/`available` + `wms_wh2_stock` + pick-bin shortage & reserve sources. |
| `tool_zone_capacity` | `zone_code`, `near_full_only` | Computes `INS-05` sellable zone fill (`PICK`/`RESERVE` vs `>= 85%`) plus separate `held_zones` (`QTN`, `DMG`, `HLD`, `RET`, `STG`). |
| `tool_stock_age_and_expiry` | `sku_id`, `bin_id` | Computes `INS-06` expired batches separately from near-expiry (`<= 30d`), ageing (`> 60d`), slow-moving (`14d` no pick), and missing expiry/receipt data. |
| `tool_count_discrepancies` | `days`, `sku_id`, `bin_id` | Computes `INS-07` latest `COMPLETED` cycle-count variances, `>= 10%` recount hints, and open adjustment refs. |
| `tool_picking_performance` | `start_date`, `end_date`, `picker_query` | Computes `INS-08` per-picker & team UPH (`60.0` std) and accuracy `%` vs 7-day baseline; flags `0` logged hours as `missing_data`. |
| `tool_staffing_and_workload` | `work_date`, `shift_filter` | Computes `INS-09` per-shift/skill available headcount vs min, `7.0h` primary capacity, workload hours, utilization `%`, and leave list. |
| `tool_operational_priorities` | *(none)* | Computes `INS-10` deterministic ranked priorities across tickets, overdue deadlines, at-risk orders, stock-outs, and staffing + up to 3 `REC` actions. |
| `tool_lookup_records` | `entity_type`, `ref_id`, `limit` | Searches/reads across **24** entity types (`staff`, `sku`, `bin`, `dock`, `equipment`, `contact`, `delivery`, `appointment`, `order`, `dispatch_slot`, `handover`, `task`, `ticket`, `count`, `discrepancy`, `adjustment`, `disposal`, `transfer`, `coverage`, `return`, `batch`, `history`, `outbox`, `audit`). |
| `tool_get_conversation_lists` | `capability`, `latest_only` | Retrieves compact numbered result lists and `recent_refs` from `sys_working_memory` to resolve ordinal references cleanly. |
| `tool_resolve_staff` | `query`, `required_skill`, `at_iso` | Checks staff roster, leave, primary/secondary skills, and workload at current or specified operating instant (`next_operating_shift` fallback outside hours). |

### 5.2 Execution Agent Toolset (`16` Tools)

The Execution Agent shares **`8` read/lookup helpers** (`tool_lookup_records`, `tool_get_conversation_lists`, `tool_resolve_staff`, `tool_inventory_and_bins`, `tool_outbound_orders`, `tool_inbound_deliveries`, `tool_staffing_and_workload`, `tool_stock_age_and_expiry`) plus **`8` prepare-only action wrappers** (which NEVER commit directly):

| Prepare Tool Name | Dispatches Action Code(s) | Core Parameters |
| :--- | :--- | :--- |
| `prepare_dock_or_handover` | `ACT-11`, `ACT-24`, `ACT-25` | `operation`, `delivery_id`, `order_id`, `dock_id`, `carrier_id`, `start_at`, `duration_min`, `operator`, `reference_no`, `reschedule` |
| `prepare_warehouse_task` | `ACT-12`, `ACT-14`, `ACT-15`, `ACT-16`, `ACT-17`, `ACT-21`, `ACT-23`, `ACT-26` | `action_code`, `delivery_id`, `batch_id`, `sku_id`, `qty`, `source`, `target`, `target_kind`, `order_id`, `return_id`, `operator`, `due_at`, `reason`, `items` |
| `prepare_stock_control_request` | `ACT-13`, `ACT-18`, `ACT-19`, `ACT-20` | `action_code`, `delivery_id`, `sku_id`, `disc_type`, `cnt_id`, `batch_id`, `batch_changes`, `request_type`, `source`, `target`, `qty`, `reason`, `note` |
| `prepare_order_priority` | `ACT-22` | `order_id`, `new_priority`, `reason` |
| `prepare_workforce_or_ticket` | `ACT-27` (`COVERAGE` / `REASSIGN`), `ACT-28` | `action_code`, `mode`, `work_date`, `shift_code`, `skill`, `headcount`, `task_ids`, `from_owner`, `new_owner`, `ticket_type`, `target_kind`, `target_id`, `severity`, `description`, `owner`, `reason` |
| `prepare_record_update_or_close` | `ACT-29` (`UPDATE`, `ESCALATE`, `CLOSE`) | `entity_ref`, `operation`, `note`, `new_status`, `new_owner`, `received_lines`, `counted_bins`, `result`, `picked_lines`, `outcome`, `target` |
| `prepare_outbox_message` | `ACT-30`, `EXT-01` | `action_code`, `report_date`, `recipient_id`, `target_id`, `purpose`, `draft_note`, `resend` |
| `prepare_batch_actions` | `BATCH` | `actions` (list of `BatchActionItem{"action_code", "params"}`) |

---

## 6. Action Registry Contracts (`ACTIONS`, 22 Handlers in `actions.py`)

| Code | Activity | Primary DB Writes on Approval | Option B (`ACT-29 CLOSE`) / Completion Stock Effect | `D17` Outbox Notice |
| :--- | :--- | :--- | :--- | :--- |
| **ACT-11** | Schedule/Reschedule Inbound Dock Appointment | Insert `tms_appointment` (`BOOKED`), optional cancel prior slot (`reschedule=True`), set `SCHEDULED` | Dock timeline only; zero stock write | **None** |
| **ACT-12** | Assign Unloading & Receipt Task | Insert `task_task` (`UNLOADING`), check `RECEIVING` skill | Sets `tms_delivery` `RECEIVED`/`PARTIAL`, creates `wms_batch` + `STG-01` stock + `RECEIPT` ledger | `ASSIGNEE_NOTICE` -> assignee |
| **ACT-13** | Record Receipt Discrepancy | Insert `wms_discrepancy` (`OPEN`, validated vs expected/received qty) | Resolved via investigation/adjustment | `DISCREPANCY_ALERT` -> `COUNTING` controller |
| **ACT-14** | Create Batch Quality Inspection Task | Insert `task_task` (`QUALITY_INSPECTION`) on `QC` worker | `PASS` or `FAIL`; `FAIL` quarantines usability via `v_stock_detail` (`HOLD`) | `ASSIGNEE_NOTICE` -> assignee |
| **ACT-15** | Assign Putaway Task (`D19`) | Insert `task_task` (`PUTAWAY`) + `task_line` on `FORKLIFT` worker; auto-slots pick -> same-SKU reserve -> empty reserve | Moves stock `STG-*` -> destination bin + `PUTAWAY` ledger row | `ASSIGNEE_NOTICE` -> assignee |
| **ACT-16** | Reserve-to-Pick Replenishment (`AC-12` Batch Ready) | Insert `1..N` `task_task` (`REPLENISH`) + FEFO/FIFO `task_line`s on `FORKLIFT` | Moves reserve -> `PCK-*` home bin + `REPLENISH` ledger row(s) | **1 grouped** `ASSIGNEE_NOTICE` per approval |
| **ACT-17** | Assign Cycle-Count Task | Insert `task_task` (`CYCLE_COUNT`) + `wms_count` (`PLANNED`) on `COUNTING` worker | Records counted qtys -> `wms_count` (`COMPLETED`), no stock write (`D3`) | `ASSIGNEE_NOTICE` -> counter |
| **ACT-18** | Raise Stock Adjustment Request | Insert `wms_adjustment_request` (`PENDING`) + `wms_adjustment_line` | Sets `FULFILLED`, adjusts `wms_stock` by `qty_change` + `ADJUSTMENT` ledger row | Notify manager/controller |
| **ACT-19** | Quarantine / Disposal Request | Insert `wms_disposal_request` (`PENDING`) (`QUARANTINE`/`DISPOSAL`) | Moves exact batch/qty to `QTN-*` or `DMG-*` + `QUARANTINE`/`DISPOSAL` ledger row | Notify assignee/supervisor |
| **ACT-20** | Stock Transfer Request (`D6`) | Insert `wms_transfer_request` (`PENDING`) (`BIN_TO_BIN`, `TO_WH02`, `FROM_WH02`) | `BIN_TO_BIN` moves `WH-01` bins; `TO_WH02`/`FROM_WH02` atomically update `WH-01` + `wms_wh2_stock` + ledger | Notify handler |
| **ACT-21** | Create Picking Task | Insert `task_task` (`PICKING`) + `task_line`s (`PICKING` skill); allows partial on short stock | Inserts `wms_pick_commitment` (`ACTIVE`), records `wms_pick_line`, advances order `PICKED` if complete | `ASSIGNEE_NOTICE` -> picker |
| **ACT-22** | Reprioritise Outbound Order | Update `erp_order.priority` + insert `erp_reprioritisation` | Immediate queue order update; blocks `PICKED+` | Notice -> assigned picker (if any) |
| **ACT-23** | Assign Packing & Verification Task | Insert `task_task` (`PACKING`) (`PICKED` orders only, `PACKING` skill) -> `PACKING` | Advances order `PACKING -> PACKED` | `ASSIGNEE_NOTICE` -> packer |
| **ACT-24** | Schedule Dispatch Slot + Loading Task | Atomic insert `tms_dispatch_slot` (`BOOKED`, `OUTBOUND` dock) + `task_task` (`LOADING`, `LOADING` skill) | Advances order `PACKED -> LOADED` | `ASSIGNEE_NOTICE` -> loader |
| **ACT-25** | Record Shipment Handover | Insert `tms_handover`, set `erp_order` `DISPATCHED`, consume `wms_pick_commitment`, deduct `wms_stock` + `DISPATCH` ledger | Immediate physical deduction of committed batches & reservation release | **None** |
| **ACT-26** | Return Inspection Task | Insert `task_task` (`RETURN_INSPECTION`, `RETURNS` skill) | `RESTOCK` moves `RET-*` -> sellable bin; `DAMAGED` stages `ACT-19` | `ASSIGNEE_NOTICE` -> handler |
| **ACT-27** | Workforce Coverage or Task Reassign | `COVERAGE`: insert `hr_coverage_request`. `REASSIGN`: update `task_task.owner_id` + `task_history` | Coverage marks `FULFILLED` on `ACT-29 CLOSE`; reassign is immediate | `COVERAGE` -> supervisor; `REASSIGN` -> new owner |
| **ACT-28** | Maintenance / Safety Ticket | Insert `task_ticket` (`OPEN`, `MAINTENANCE`/`SAFETY` on `ZONE`/`EQUIPMENT`) | Updated/escalated/closed via `ACT-29` | Notice -> ticket owner |
| **ACT-29** | Update, Escalate, or Close Record | Validates state transition (`OPEN -> ESCALATED/CLOSED`, requests `PENDING -> FULFILLED`, etc.) + `task_history` | Executes Option B physical stock move where applicable (`D22`) | `ESCALATE` -> supervisor + owner; `CLOSE` -> **None** |
| **ACT-30** | Send Daily Performance Summary | Insert `task_outbox` (`DAILY_SUMMARY` to `OPS-01` from `INS-02/04/08` + today's actions) | Single-step mock outbox write (`dup_key` prevents accidental daily resend) | `DAILY_SUMMARY` -> Ops Manager |
| **EXT-01** | Supplier / Carrier Follow-Up Message | Insert `task_outbox` (`EXTERNAL` to verified non-null contact email with DB facts) | Single-step mock outbox write (`dup_key` prevents duplicate daily sends) | `EXTERNAL` -> Supplier / Carrier contact |
| **BATCH** | Atomic Multi-Action Composite | Executes validated sequence of actions inside one `BEGIN IMMEDIATE` commit | Per constituent action | Combined notices per entry rules |

---

## 7. FastAPI HTTP API (`backend/app/main.py` — 16 Endpoints) & UI Console

### 7.1 Complete `/api/*` Endpoint Inventory

| Method | Path | Purpose | LLM Involved? |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/health` | Returns DB readiness, active `as_of` UTC instant, and IST `business_date`. | No |
| `GET` | `/api/conversations` | Lists saved manager conversations ordered by recency. | No |
| `POST` | `/api/conversations` | Creates a new persisted conversation ID (`conv-*`). | No |
| `GET` | `/api/conversations/{conversation_id}` | Restores transcript (`sys_turn`), working memory, and active `PENDING` preview (`UJ-28`). | No |
| `POST` | `/api/conversations/{conversation_id}/messages` | Runs one LangGraph turn; returns HTTP **`409`** if a preview is already `PENDING`. | Yes (except fast-route insights) |
| `GET` | `/api/conversations/{conversation_id}/preview` | Fetches current `PENDING` preview for a conversation, if any. | No |
| `POST` | `/api/previews/{preview_id}/approve` | Verifies `expected_content_hash`, re-validates in `BEGIN IMMEDIATE`, commits, reads back, logs audit. | No |
| `POST` | `/api/previews/{preview_id}/reject` | Marks preview `REJECTED`, writes audit event only (`D5`), unlocks chat. | No |
| `POST` | `/api/previews/{preview_id}/edit` | Direct structured JSON field patch (`SUPERSEDED` old -> new `PENDING` preview). | No |
| `POST` | `/api/previews/{preview_id}/revise` | Natural-language revision or alternative lookup (`PreviewEditDecision`: `revise` vs `suggest`). | Yes |
| `GET` | `/api/records/{kind}` | Lists operational entities across supported kinds (`task`, `ticket`, `order`, `delivery`, `appointment`, `dispatch_slot`, `handover`, `adjustment`, `disposal`, `transfer`, `count`, `discrepancy`, `return`, `sku`, `bin`, `staff`, etc.). | No |
| `GET` | `/api/records/{kind}/{ref_id}` | Reads back a single enriched record (e.g., `task` lines + `owner_name`) for UI verification. | No |
| `GET` | `/api/outbox` | Lists `task_outbox` mock notifications with resolved recipient names/roles/emails. | No |
| `GET` | `/api/audit` | Lists append-only `sys_audit` trace events parsed with `detail` JSON + correlation IDs. | No |
| `GET` | `/api/pulse` | Live KPI counters powering the UI header (`priorities`, `overdue`, `atRisk`, `lowBins`). | No |
| `GET` | `/api/insights/{code}` | Direct deterministic execution of `INS-01`..`INS-10` for the dashboard (`UJ-27` offline safety). | No |

*Static SPA hosting:* If `frontend/dist` exists, `main.py` mounts `/` with `StaticFiles(directory=..., html=True)` after registering all `/api/*` routes.

### 7.2 React Console Structure (`frontend/src/`)

- **`App.jsx` & `api/client.js`:** Top-level workspace state, persistent `localStorage` conversation restore (`wh_conv_id`), live pulse polling, and `409`/error banner handling.
- **`PulseHeader.jsx`:** Displays live `IST` business clock plus clickable KPI chips (`Priority Risks`, `Overdue Inbound`, `At-Risk Orders`, `Low Pick Bins`) jumping directly to the corresponding insight panel.
- **`Sidebar.jsx`:** Navigation across the 5 views (`Copilot Chat`, `Live Insights (10)`, `Warehouse Records` across 16 tabs, `Mock Outbox`, `Audit Trace`), multi-conversation switcher (`+ New`), and hardcoded safety-boundary badges.
- **`ChatWorkspace.jsx` & `ActionPreviewGate.jsx`:** Starter quick prompts (`STARTER_PROMPTS`), conversational transcript, disabled-composer enforcement while awaiting approval, and `ActionPreviewGate` exposing **`Approve & Execute`**, **`Edit Proposal`** (**Tell the Copilot What to Change (or Ask for Options)** -> **`Apply or Ask`**), and **`Reject`**.
- **Read-Only Explorer Views:** `InsightsView.jsx`, `RecordsView.jsx`, `OutboxView.jsx`, `AuditView.jsx` backed by `DataTable.jsx`, `StatusPill.jsx`, `ViewModeToggle.jsx` (Table / Raw JSON toggle), `ToastBanner.jsx`, `utils/humanize.js`, `utils/formatters.jsx`, and `styles/tokens.css` (generated from [MASTER.md](../design-system/warehouse-manager-copilot/MASTER.md)).
