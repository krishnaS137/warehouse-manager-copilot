# 06 — Insights-to-Action Demonstration & Known Limitations (Assignment §6 & §8.6)

---

## 1. End-to-End Insights-to-Action Demonstration (§6 & §8.6)

The transcript and API payloads below were captured directly from FastAPI `TestClient` against a freshly seeded `demo` database (`--profile demo --days 21 --rng-seed 42`, fixed clock `2026-12-16T09:30:00Z` / `Asia/Kolkata` business date `2026-12-16`) using a scripted deterministic `ModelGateway` runnable so every DB read, preview hash, lock, revision, ledger move, outbox notice, and pulse change runs through the exact production code path.

### Step 1 — Initial Facility State & Pulse Check

- `GET /api/health` -> `200 OK`:
  ```json
  { "status": "ok", "as_of": "2026-12-16T09:30:00Z", "business_date": "2026-12-16" }
  ```
- `GET /api/pulse` -> `200 OK` *(before any action)*:
  ```json
  { "priorities": 7, "overdue": 4, "atRisk": 5, "lowBins": 6 }
  ```

### Step 2 — Read-Only Insight Inquiry (`INS-04`)

Manager starts a conversation (`POST /api/conversations` -> `conv-8c154ddcb7`) and asks:
> **"Which picking bins are low on stock?"**

- `POST /api/conversations/conv-8c154ddcb7/messages` -> `200 OK`:
  - `route`: `"insights"` *(handled directly via fast read-only router + `tool_inventory_and_bins(low_only=True)`)*
  - `preview`: `null` *(zero database writes permitted)*
  - `reply`: `"Six picking bins are below minimum, including Instant Coffee 100 g (10 of 80 capacity, minimum 20, with reserve stock available). I recommend assigning reserve-to-pick replenishment to an on-shift forklift operator."`

### Step 3 — Action Request, Preview Gate & Server Chat Lock (`HTTP 409`)

Manager follows up cleanly using conversation context:
> **"Assign replenishment for Instant Coffee 100 g to Ravi Chauhan"**

- `POST /api/conversations/conv-8c154ddcb7/messages` -> `200 OK`:
  - `status`: `"waiting_approval"`, `route`: `"execution"`
  - Created preview **`PRV-000001`** (`action_code: "ACT-16"`, `status: "PENDING"`):
    - `content_hash`: `"83ea74e554a710fc5fd898438146c9dc1b7780697c912179d2ed704e9e7c95fd"`
    - `payload`: `{"sku_id": "SKU-1008", "pick_bin_id": "PCK-A-08", "source_bin_id": "RSV-A-08", "qty": 70, "operator": "EMP-09", "due_at": "2026-12-16T11:30:00Z"}`
    - `summary`: `"Replenish 70 units of Instant Coffee 100 g (a bin in Reserve Zone A -> Instant Coffee 100 g bin in Pick Zone A), assigned to Ravi Chauhan."`
    - `effects`: `["Create replenishment task (stock updates once the task is completed)", "Notify Ravi Chauhan"]`
- **Attempting to bypass approval (`POST /api/conversations/conv-8c154ddcb7/messages` `"Check orders"`)** immediately returns **`409 Conflict`**:
  ```json
  {
    "detail": {
      "status": "waiting_approval",
      "reason": "Approve, edit, or reject the pending preview before sending new chat messages."
    }
  }
  ```

### Step 4 — Natural-Language Revision (`Edit Proposal` -> `/revise`)

Before approving, the manager clicks **Edit Proposal** in `ActionPreviewGate` and asks:
> **"Make it 30 units"**

- `POST /api/previews/PRV-000001/revise` -> `200 OK`:
  - `status`: `"superseded"`, `old_preview_id`: `"PRV-000001"`
  - New preview **`PRV-000002`** replaces `PRV-000001` with updated `content_hash` (`"894068d4c69e3f5104faec2c8acadd5f6b25a8b61ace535dccf0b274b1208ec3"`), `qty: 30`, and unchanged destination/operator (`PCK-A-08`, `RSV-A-08`, `EMP-09`).

### Step 5 — Explicit Manager Approval, Read-Back & Outbox Notice (`D17`)

Manager clicks **Approve & Execute**:
- `POST /api/previews/PRV-000002/approve` -> `200 OK`:
  - `status`: `"committed"`, `replayed`: `false`, `result_ref`: **`"TSK-000011"`**
  - Persisted `task_task`: `task_type="REPLENISH"`, `title="Replenish PCK-A-08 (30 x SKU-1008)"`, `owner_id="EMP-09"`, `status="OPEN"`, `work_units=30.0`.
- **Read-back verification (`GET /api/records/task/TSK-000011`):** Confirms `owner_name: "Ravi Chauhan"` and exact FEFO/FIFO reserved batch lines:
  - Line 1: `23` units of `SKU-1008`, `LOT-261114-008` (`RSV-A-08 -> PCK-A-08`)
  - Line 2: `7` units of `SKU-1008`, `LOT-261126-026` (`RSV-A-08 -> PCK-A-08`)
- **Mock Outbox verification (`GET /api/outbox`):** Emits **`MSG-000001`** (`ASSIGNEE_NOTICE` to `EMP-09` `Ravi Chauhan`, `EVENING shift`, `status="SENT"`). Physical `wms_stock` remains unchanged until Option B floor completion (`D3`).

### Step 6 — Option B Completion (`ACT-29 CLOSE`) & Live Pulse Improvement

Manager confirms floor completion (`"Close task TSK-000011: completed replenishment"`):
- Execution prepares **`PRV-000003`** (`ACT-29`, `operation="CLOSE"`, `entity_ref="TSK-000011"`).
- On `POST /api/previews/PRV-000003/approve`:
  - `TSK-000011` transitions `OPEN -> DONE` (`closed_at: "2026-12-16T09:30:00Z"`).
  - `wms_stock` moves `30` units (`RSV-A-08 -> PCK-A-08`) across both committed batches with matching `REPLENISH` entries in `wms_movement`.
  - No extra completion notification is emitted (`D17`).
- **`GET /api/pulse` after completion confirms live impact (`lowBins` dropped `6 -> 5`):**
  ```json
  { "priorities": 7, "overdue": 4, "atRisk": 5, "lowBins": 5 }
  ```

### Step 7 — Safe Rejection Hygiene (`D5`, `AC-6`, `UJ-04`)

Manager requests `"Raise a LOW safety ticket for RSV-B"` (`PRV-000004`, `ACT-28`), then clicks **Reject**:
- `POST /api/previews/PRV-000004/reject` (`{"reason": "False alarm"}`) -> `200 OK`:
  ```json
  { "status": "rejected", "preview_id": "PRV-000004", "reason": "False alarm", "correlation_id": "corr-410a3960a246" }
  ```
- Audit trace (`GET /api/audit` -> **`AUD-000025`**) logs `actor="MANAGER"`, `event_type="REJECTED"`, `entity_ref="PRV-000004"`, while zero rows are inserted into `task_ticket` or `task_outbox`.

---

## 2. Known Limitations & Out-of-Scope Boundaries (§8.6)

| Category | Current Limitation & Impact |
| :--- | :--- |
| **Single Active Warehouse (`WH-01`)** | `WH-02` is represented solely as aggregate SKU stock in `wms_wh2_stock` for `ACT-20` inbound/outbound transfers (`D6`). Independent `WH-02` order fulfillment, `WH-02` bin layout, or third facilities (`WH-03+`) are intentionally blocked (`AC-10`). Perishable transfers `WH-02 -> WH-01` are blocked because `WH-02` tracks no expiry dates (`D30`). |
| **Simulated Integrations & Outbox** | All four enterprise modules (WMS, ERP, TMS, HR) share one local SQLite file (`warehouse.db`). Notifications (`EXT-01`, `ACT-30`, `D17` notices) write to `task_outbox` rather than calling external email/SMTP/SMS gateways, and contact emails cannot be added or modified via chat (`test_chat_supplied_email_cannot_override_or_mutate_contacts`). |
| **Perishable Expiry & QC Release Scope** | As noted in [08-decision-log.md](../Documents/Warehouse_Manager_Copilot_Blueprint/blueprint/08-decision-log.md), batches held due to `QC FAIL` or missing `expiry_date` (`HOLD` in `v_stock_detail`) are strictly excluded from sellable allocation, and general conversational actions to rewrite batch expiry dates or override a `FAIL` QC state are not part of the initial 30-activity scope (`ACT-19` quarantine/disposal handles disposition). |
| **Single-Manager Security Model** | Designed for trusted local single-operator evaluation (`127.0.0.1:8000`). No user authentication, role-based access control (RBAC), TLS termination, or multi-tenant isolation is built in (`08-decision-log.md`). |
| **LLM Quota, Latency & Offline CI** | Live chat requires external API credentials (`GEMINI_API_KEY`, `GROQ_API_KEY`) or an OpenAI-compatible server (`LLM_BASE_URL`), subject to third-party rate limits and latency spikes (`up to ~20s` observed in `warehouse.db` telemetry). All **56** automated `pytest` tests validate agent graph behavior using mocked/scripted models (`ModelGateway`) rather than calling live paid/free-tier endpoints in CI; during complete LLM outage, chat pauses safely while **Live Insights (10)**, **Warehouse Records**, **Mock Outbox**, and **Audit Trace** remain functional. |
| **UI Interaction Verification Scope** | Automated backend/HTTP suites verify the full API, preview gate, database triggers, and seeded calculations end to end, while visual browser clicks are verified against manual walkthrough procedures in [TESTING_GUIDE.md](../TESTING_GUIDE.md) rather than a Playwright/browser harness. |
