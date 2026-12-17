# 05 — AI Usage Evidence: Prompts, Reviews & Fixes (Assignment §8.5)

This repository retains explicit, inspectable evidence of how AI tools were planned, prompted, constrained, audited, and corrected across the lifecycle of Warehouse Manager Copilot — strictly separating **AI reasoning** from **deterministic calculation and persistent state mutation**.

---

## 1. Documented Planning & Architecture Trail (`Documents/`)

The `Documents/` directory preserves the staged engineering artifacts produced prior to and during implementation:

| Stage | Retained Artifact | Evidence Highlights |
| :--- | :--- | :--- |
| **Workflow & Mentoring Rules** | [SKILL.md](../Documents/Warehouse_Manager_Copilot_Blueprint/source-documents/SKILL.md) | Establishes strict phased gates: no coding before domain, data, architecture, and safety contracts are approved; code math separated from LLM prose. |
| **Phase 0/1 Roadmap** | [warehouse-copilot-roadmap.md](../Documents/Warehouse_Manager_Copilot_Blueprint/source-documents/warehouse-copilot-roadmap.md) | Maps all `30` activities (`INS-01`–`10`, `ACT-11`–`30`), identifies early open questions (clock timezone, Option B writes, `WH-02` scope), and plans small verified increments. |
| **Phase 2 Formal Specs** | [Warehouse Manager Copilot Phase 2 Requirements (v1.0).pdf](../Documents/Warehouse_Manager_Copilot_Blueprint/source-documents/Warehouse%20Manager%20Copilot%20Phase%202%20Requirements%20%28v1.0%29.pdf) | Defines formal specs for `D1`–`D24`, `IC-1`–`IC-6`, `AC-1`–`AC-13`, `REC-1`–`REC-6`, `D17` notifications, `UJ-01`–`UJ-31`, and `NFR-1`–`NFR-13`. |
| **Phase 4 Data & Seed Handoff** | [message (4).txt](../Documents/message%20%284%29.txt) | Consolidates `D1`–`D34`, SQL DDL/views/triggers, 24 SKU master specs, 10-staff shift matrix (`D25`), self-checks (`T-ROSTER`..`T-COVER`), and known limitations into a reproducible Phase 5 handoff prompt. |
| **Phase 5 Pre-Code Blueprints** | [`Documents/Warehouse_Manager_Copilot_Blueprint/blueprint/`](../Documents/Warehouse_Manager_Copilot_Blueprint/blueprint/) (`00`–`10`) | Contains [`00-blueprint-review.md`](../Documents/Warehouse_Manager_Copilot_Blueprint/blueprint/00-blueprint-review.md) and [`08-decision-log.md`](../Documents/Warehouse_Manager_Copilot_Blueprint/blueprint/08-decision-log.md) recording human review overrides (e.g., partial pick commitment protection, React+FastAPI over Streamlit, read-back retry rules). |
| **UI Design Token Spec** | [MASTER.md](../design-system/warehouse-manager-copilot/MASTER.md) | Generated UI design token specification (`2026-12-16`) directly translated into [frontend/src/styles/tokens.css](../frontend/src/styles/tokens.css). |

---

## 2. Production System Prompts & Safeguard Design

All agent prompts live inspectably in [`backend/app/agent/graph.py`](../backend/app/agent/graph.py) and follow a **least-privilege / deterministic-authority** model measured continuously via [`tools/measure_tokens.py`](../tools/measure_tokens.py):

1. **`COORDINATOR_PROMPT` (`1,477` chars / `~370` tok):** Routes to `insights`, `execution`, `insights_then_execution`, `clarify`, or `refuse`, with explicit rules against unnecessary clarification when specialists possess DB resolution tools (`tool_resolve_staff`, `tool_lookup_records`) and strict refusal rules for out-of-scope warehouses (`WH-03+`), approval bypasses, and chat-supplied email mutations.
2. **`INSIGHTS_PROMPT` (`929` chars / `~233` tok):** Restricted strictly to read-only `insights_tools` (`13` tools); forbids inventing missing metrics or internal IDs in prose.
3. **`EXECUTION_PROMPT` (`2,303` chars / `~576` tok):** Restricted to read helpers + `prepare_*` draft tools; requires immediate pause once a preview is prepared (`stop_on_preview`), distinguishes `ACT-30` (internal ops manager daily summary) from `EXT-01` (supplier/carrier outreach), and points reassignments to `ACT-27 REASSIGN`.
4. **`PREVIEW_EDIT_ROUTER_PROMPT` (`572` chars / `~143` tok):** Classifies natural-language **"Edit Proposal"** instructions into `"revise"` (supersede preview in `EXECUTION`) vs. `"suggest"` (answer alternatives via `INSIGHTS + tool_resolve_staff` and release preview back to chat).

### Supporting Inspection Utilities (`tools/`)
- [`tools/extract_sql.py`](../tools/extract_sql.py) — extracted Phase 4 SQL DDL (`schema.sql`, `reference.sql`) cleanly from [`message (4).txt`](../Documents/message%20%284%29.txt).
- [`tools/measure_tokens.py`](../tools/measure_tokens.py) — benchmarks prompt chars, tool-schema token burn across scoped steps (`~885` tok coordinator, `~9,629` tok 2-step execution), and `sys_audit` latency/token averages.
- [`tools/inspect_audits.py`](../tools/inspect_audits.py) — inspects recent `AGENT_CALL` outcomes, `TOOL_CALL` chains, and failure diagnostics inside `warehouse.db`.

---

## 3. Repository Build Timeline & Concrete Bugs Caught / Fixed

The Git commit history (**28 commits** from `62ee296` to `97af21e` on branch `rebuilding`) documents iterative AI-assisted implementation followed by human/test verification and targeted fixes:

1. **Incremental Foundation (`62ee296` -> `3cf7660`, PR #1):** FastAPI health skeleton -> SQLite schema/repositories/migrations -> durable previews -> seed CLI & stock reconciliation (`Backend-setup`).
2. **Agent Layer & Insights/Execution Expansion (`c54e4a0` -> `a0bf5e1`, PRs #2 & #3):** `ModelGateway`, LangGraph coordinator, replenishment assessment, bin capacity/commitments, cycle count discrepancies, zone capacity/stock age, and inbound insights.
3. **Architecture Consolidation & Rebuild (`7d0749c` -> `5f91ee9`):**
   - `7d0749c` / `6d0edfd`: Committed reviewed blueprint specs (`00`–`10`) and rebuilt cleanly around `backend/sql/` (`schema.sql`, `reference.sql`, `guards.sql`), modular domain/preview/actions layers, and the React 19 + Vite console.
   - `2aa8435`: Refactored structure and authored initial `TESTING_GUIDE.md` verification checklist.
   - `dfce58a`: Hardened `ACTIONS` registry (`22` handlers), preview hash validation, `ModelGateway` fallbacks, and added `tools/inspect_audits.py`.
   - `5f91ee9`: Added React redesign aligned with `MASTER.md`, humanized display formatting (`humanize.js`), natural date/time parsing (`resolve_date_input` / `resolve_datetime_input`), composite `BATCH` previews, natural-language `/revise`, contact-email lock against prompt injection, and `tools/measure_tokens.py`.

### Real Defects Surfaced & Fixed (`97af21e` + Regression Tests)

Telemetry captured in local `backend/data/warehouse.db` (`371` `AGENT_CALL` rows showing transient `503`/empty errors on `openai_compat` & Gemini models and successful failovers) directly guided the final hardening commit **`97af21e`** (`test_agent.py` + `test_actions.py` regressions):

| Observed Bug / Edge Case | Root Cause Found | Fix Verified in Code & Tests |
| :--- | :--- | :--- |
| **Gemini 2.5/3+ multi-step tool loop 400 error / blank output** | Converting AIMessage tool calls dropped Gemini `thought_signature` parts (`additional_kwargs` / block metadata), or models returned empty string / `finish_reason` without tool calls on retry. | `gateway.py` preserves `thought_signature` on Gemini tool rounds while stripping incompatible fields for Groq/OpenAI handoff; `_is_empty_response` converts blank completions into retryable errors with automatic failover (`test_gateway_503_empty_response_failover_and_gemini_thought_signature`). |
| **Stale `insights_summary` leaking across chat turns** | LangGraph `SqliteSaver` persisted `insights_summary` in thread checkpoint state and re-emitted old insight text on subsequent action-only turns. | `run_chat_turn` resets `insights_summary`, `execution_summary`, `final_reply`, and `preview` on every new manager turn (`test_per_turn_insights_summary_reset_on_execution_followup`). |
| **Stock/bin bypass via `0 -> >0` `wms_stock` update & unsafe `QC FAIL` stock** | `INSERT`-only one-SKU-per-bin trigger could miss updates reusing an emptied bin; failed QC batches or perishable lots without `expiry_date` risked looking usable. | Added `guards.sql` trigger `trg_stock_sku_bin_upd` and hardened `v_stock_detail` to enforce `HOLD` on `QC FAIL` and unknown perishable expiry (`test_db.py`). |
| **Competing outbound orders over-claiming picked stock** | Virtual `v_reserved` needed physical distinction between unpicked demand and already-picked pallets prior to `ACT-25` handover. | Added `wms_pick_commitment` table + `v_commitment` in `guards.sql` (`test_competing_order_protects_picked_commitments_first`). |
| **Prompt injection trying to redirect supplier emails from chat** | Ad-hoc email addresses in chat prompts risked overriding trusted `tms_contact.email` rows. | Coordinator/validator refuses chat-driven email mutations and ignores chat-supplied recipient addresses (`test_chat_supplied_email_cannot_override_or_mutate_contacts`). |
| **Scoped Execution agent missing `EXT-01` or `ACT-27 REASSIGN` in `inbound` turns** | Aggressive `execution_scope="inbound"` tool pruning omitted `prepare_outbox_message` (`EXT-01`) or `prepare_workforce_or_ticket` (`REASSIGN`), or tripped on misrouted `ACT-30` inside `BATCH` + repeated empty/Pydantic schema errors. | Expanded `select_execution_tools` scope rules and added `_run_tool_loop` schema/empty recovery (`test_inbound_scope_exposes_outbox_and_recovers_from_misrouted_act30_batch`, `test_inbound_scope_includes_reassign_and_tool_loop_recovers_from_empty_and_schema_errors`). |

---

## 4. Disclosure on External Chat History

Iterative pair-programming prompts and intermediate exploratory chat turns occurred in external IDE/chat sessions outside version control. Within the repository, verifiable AI evidence rests on the checked-in source specifications ([`Documents/`](../Documents/)), design token output ([`MASTER.md`](../design-system/warehouse-manager-copilot/MASTER.md)), inspector utilities ([`tools/`](../tools/)), prompt definitions (`backend/app/agent/graph.py`), automated tests (`backend/tests/`), live audit samples, and the **28** Git commits on `rebuilding`.
