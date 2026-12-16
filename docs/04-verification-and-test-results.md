# 04 — Verification, Automated Test Suite & Results (Assignment §8.4)

This document records the observed automated test suite (`56` deterministic offline `pytest` tests), synthetic seed self-check results, full traceability across all `30` assignment activities (`INS-01`–`INS-10`, `ACT-11`–`ACT-30`) plus `EXT-01` and `BATCH`, failure-mode coverage (missing data, denied approval, tool failure, duplicate blocking), user journeys (`UJ-01`–`UJ-31`), NFRs (`NFR-1`–`NFR-13`), and token/latency telemetry benchmarks.

> See [TESTING_GUIDE.md](../TESTING_GUIDE.md) for interactive manual verification checklists across the Web UI and `worldsim` CLI.

---

## 1. Automated Test Suite Results (`pytest backend\tests -v`)

All **56 tests** run offline in deterministic mode (using fixed `Clock` fixtures and scripted/mock `ModelGateway` clients in `test_agent.py` and `test_api.py` so zero external API calls or keys are required):

- **Command:** `python -m pytest backend\tests -v` (`pytest.ini` configures `testpaths = backend/tests` and `pythonpath = backend`)
- **Latest Observed Result:** **`56 passed`** (`0` failed, `0` skipped)

| Test Module | Count | Verified Tests & Scope |
| :--- | :---: | :--- |
| [test_db.py](../backend/tests/test_db.py) | 15 | `test_schema_loads_with_views_and_reference_data`, `test_foreign_keys_are_enforced`, `test_ids_are_sequential_and_roll_back_with_the_transaction`, `test_audit_is_append_only`, `test_business_date_uses_ist_not_utc`, `test_clock_override_text_and_naive_time_rejected`, `test_one_sku_per_bin_and_home_bin_rules`, `test_capacity_enforced_on_insert_and_update_and_key_is_immutable`, `test_expired_status_comes_from_zone_plus_business_date`, `test_dock_rules_clash_direction_and_no_revive`, `test_zero_to_positive_stock_update_cannot_bypass_sku_bin_rules`, `test_qc_fail_and_perishable_unknown_expiry_are_held_not_usable`, `test_pick_commitment_and_adjustment_line_tables`, `test_maybe_fail_rolls_back_transaction`, `test_reset_db_and_config_defaults` |
| [test_seed.py](../backend/tests/test_seed.py) | 6 | `test_seed_profiles_pass_all_self_checks[demo]`, `test_seed_profiles_pass_all_self_checks[clean]`, `test_seed_profiles_pass_all_self_checks[test]`, `test_seed_is_reproducible_and_date_relative`, `test_demo_seed_pins_cover_all_insights`, `test_cli_seed_and_worldsim` |
| [test_insights.py](../backend/tests/test_insights.py) | 6 | `test_all_ten_insights_run_on_demo_seed`, `test_clean_seed_gives_empty_exception_insights`, `test_missing_plan_and_zero_plan_handling`, `test_competing_order_protects_picked_commitments_first`, `test_staff_resolution_ravi_ambiguity_and_fefo_order`, `test_ins10_does_not_recommend_act12_when_unloading_task_already_open` |
| [test_actions.py](../backend/tests/test_actions.py) | 11 | `test_preview_lock_reject_edit_idempotency_and_rollback`, `test_stale_state_refuses_approval_and_creates_no_write`, `test_inbound_chain_and_discrepancy_and_qc_fail`, `test_default_due_evening_clamping_and_batch_replenishment_ac12`, `test_outbound_partial_pick_pack_load_handover`, `test_counts_adjust_quarantine_transfer_returns_tickets_summary_ext01`, `test_autonomous_db_resolution_across_actions_and_batch_capacity`, `test_natural_dates_times_dock_labels_and_delivery_names`, `test_reassign_staff_discovery_generic_hints_and_customer_id_resolution`, `test_act30_rejects_supplier_params_and_ext01_batch_handles_missing_email`, `test_act11_rejects_arrived_delivery_and_act12_conflict_guides_reassignment` |
| [test_agent.py](../backend/tests/test_agent.py) | 17 | `test_insight_then_followup_creates_preview_and_enforces_lock`, `test_mixed_request_uj15_and_bypass_refusal_uj26`, `test_provider_fallback_and_total_outage_uj27`, `test_per_turn_insights_summary_reset_on_execution_followup`, `test_gateway_fail_fast_cooldown_and_multi_model_builders`, `test_tool_loop_guards_repeated_empty_calls`, `test_tool_get_conversation_lists_is_compact_by_default`, `test_compact_insights_expired_memory_and_bin_lookup_and_act19_autoresolve`, `test_gateway_caches_runnables_routes_coordinator_lite_and_logs_usage`, `test_fast_router_skips_coordinator_only_for_clean_readonly_queries`, `test_working_memory_cues_scoped_tool_pruning_and_400_failover`, `test_agent_receives_warehouse_clock_and_resolves_tomorrow_dock_schedule`, `test_staff_lookup_outside_hours_insights_tool_and_lookup_enrichment`, `test_inbound_scope_exposes_outbox_and_recovers_from_misrouted_act30_batch`, `test_chat_supplied_email_cannot_override_or_mutate_contacts`, `test_gateway_503_empty_response_failover_and_gemini_thought_signature`, `test_inbound_scope_includes_reassign_and_tool_loop_recovers_from_empty_and_schema_errors` |
| [test_api.py](../backend/tests/test_api.py) | 1 | `test_full_http_approval_lock_edit_restart_and_degraded_insights` |

---

## 2. Deterministic Seed Self-Checks & Insight Output Snapshots

Running `seed_database(..., days=21, rng_seed=42)` at fixed clock `2026-12-16T09:30:00Z` (`Asia/Kolkata` business date `2026-12-16`) passes all **6 built-in `verify_seed()` assertions** across every profile:
- `T-ROSTER`: `True` (all 10 staff satisfy shift minimum headcount & required skills across `MORNING` / `EVENING`).
- `T-RECON`: `True` (every `(batch_id, bin_id)` row in `wms_stock` equals `OPENING` + `wms_movement` ledger deltas).
- `T-CAP`: `True` (no active bin load exceeds `wms_bin.capacity_units`).
- `T-REF`: `True` (zero orphaned foreign keys).
- `T-DUP`: `True` (zero duplicate open tasks, counts, adjustments, disposals, transfers, tickets, appointments, or slots).
- `T-COVER`: `True` (demo profile populates all 10 insight scenarios).

### Observed `demo` vs. `clean` Insight Baseline (`2026-12-16T09:30:00Z`)

| Insight | `demo` Status & Count | Observed `demo` Key Output | `clean` Status & Count |
| :--- | :--- | :--- | :--- |
| **`INS-01`** | `ok` (`7` items) | `due_today=7`, `overdue=4`, `missing_eta_count=1`; top item `DLV-000099` (`Deccan Pharma`, `PARTIAL` `65/80`, `4.0h` late) | `empty` (`0` items) |
| **`INS-02`** | `ok` (`2` items) | `RECEIVING` `430` vs `500` plan (`-70`, `-14.0%`); `DISPATCH` `actual=430` | `ok` (`2` items; `receiving=217`, `dispatch=484`) |
| **`INS-03`** | `ok` (`5` items) | `at_risk_count=5`, `unassessed_cutoff_count=1`; top `SO-000559` (`URGENT`, `Kalyan Mart`, `PAST_CUTOFF`, `NO_DISPATCH_SLOT`) | `empty` (`0` items) |
| **`INS-04`** | `ok` (`7` items) | `flagged_count=7`, `low_pick_bins=6`; `SKU-1019` (`Cow Ghee 500 ml`: `0` usable, `900` QTN, `-25` available, `75` in `WH-02`) | `ok` (`10` items; `low_pick_bins=0`) |
| **`INS-05`** | `ok` (`2` items) | `RSV-B` `90.0%` (`9000/10000`), `PCK-A` `87.0%`; `held_zones` separate (`QTN 90.0%`, `DMG 3.6%`, `HLD 2.5%`, `RET 1.9%`, `STG 1.8%`) | `empty` (`0` sellable near-full; `held_zones` `0.0%`) |
| **`INS-06`** | `ok` (`26` items) | `expired_count=2` (`LOT-260912-127` `-4d`, `LOT-260917-126` `-1d`), `flagged_active_count=26`, top near-expiry `6d` (`SKU-1016`) | `ok` (`29` items; `expired_count=0`) |
| **`INS-07`** | `ok` (`3` items) | `discrepancy_count=3` (`CNT-000003` `Basmati Rice` `-10.0%` `needs_recount=true`; `Toor Dal` `-5%`; `Sunflower Oil` `-6%`) | `empty` (`0` discrepancies) |
| **`INS-08`** | `missing_data` (`5` items) | Team `500` units / `7.02h` = `71.2 u/h` (`95.9%` acc) vs `60.0` std; `EMP-09` has `0` picking hours logged (`cannot calculate`) | `ok` (`5` items; `56.9 u/h`, `100.0%` acc) |
| **`INS-09`** | `ok` (`17` items) | `on_leave`: `EMP-06`, `EMP-07` (`EVENING`); `MORNING FORKLIFT` `2` vs `1` min, `11.6%` util | `ok` (`17` items; `on_leave=[]`) |
| **`INS-10`** | `ok` (`7` of `22`) | Tier 1 #1: `TKT-000001` (`CRITICAL SAFETY ticket on PCK-A` — `Oil spill near aisle PCK-A-04` -> `ACT-29`) | `ok` (`7` of `10`) |

---

## 3. Full Activity Traceability Matrix (All 30 Activities + `EXT-01` + `BATCH`)

| Capability | Code Module & Function / Spec | Primary Automated Tests Covering Happy & Failure Paths |
| :--- | :--- | :--- |
| **`INS-01`** | `insights.ins_01_inbound_status` | `test_all_ten_insights_run_on_demo_seed`, `test_clean_seed_gives_empty_exception_insights`, `test_demo_seed_pins_cover_all_insights` |
| **`INS-02`** | `insights.ins_02_daily_plan_comparison` | `test_all_ten_insights_run_on_demo_seed`, `test_missing_plan_and_zero_plan_handling` |
| **`INS-03`** | `insights.ins_03_order_risk` | `test_all_ten_insights_run_on_demo_seed`, `test_clean_seed_gives_empty_exception_insights`, `test_competing_order_protects_picked_commitments_first` |
| **`INS-04`** | `insights.ins_04_sku_and_pick_bin_stock` | `test_all_ten_insights_run_on_demo_seed`, `test_insight_then_followup_creates_preview_and_enforces_lock` |
| **`INS-05`** | `insights.ins_05_zone_capacity` | `test_all_ten_insights_run_on_demo_seed`, `test_clean_seed_gives_empty_exception_insights` |
| **`INS-06`** | `insights.ins_06_stock_age_expiry` | `test_all_ten_insights_run_on_demo_seed`, `test_expired_status_comes_from_zone_plus_business_date`, `test_compact_insights_expired_memory_and_bin_lookup_and_act19_autoresolve` |
| **`INS-07`** | `insights.ins_07_count_discrepancies` | `test_all_ten_insights_run_on_demo_seed`, `test_clean_seed_gives_empty_exception_insights` |
| **`INS-08`** | `insights.ins_08_picking_performance` | `test_all_ten_insights_run_on_demo_seed` (`missing_data` when 0 hours logged), `test_clean_seed_gives_empty_exception_insights` |
| **`INS-09`** | `insights.ins_09_staffing_workload` | `test_all_ten_insights_run_on_demo_seed`, `test_staff_resolution_ravi_ambiguity_and_fefo_order` |
| **`INS-10`** | `insights.ins_10_operational_priorities` | `test_all_ten_insights_run_on_demo_seed`, `test_ins10_does_not_recommend_act12_when_unloading_task_already_open`, `test_full_http_approval_lock_edit_restart_and_degraded_insights` |
| **`ACT-11`** | `actions._prep_act11` / `_exec_act11` | `test_inbound_chain_and_discrepancy_and_qc_fail`, `test_natural_dates_times_dock_labels_and_delivery_names`, `test_act11_rejects_arrived_delivery_and_act12_conflict_guides_reassignment`, `test_dock_rules_clash_direction_and_no_revive` |
| **`ACT-12`** | `actions._prep_act12` / `_exec_act12` | `test_inbound_chain_and_discrepancy_and_qc_fail`, `test_act11_rejects_arrived_delivery_and_act12_conflict_guides_reassignment` |
| **`ACT-13`** | `actions._prep_act13` / `_exec_act13` | `test_inbound_chain_and_discrepancy_and_qc_fail` |
| **`ACT-14`** | `actions._prep_act14` / `_exec_act14` | `test_inbound_chain_and_discrepancy_and_qc_fail`, `test_qc_fail_and_perishable_unknown_expiry_are_held_not_usable` |
| **`ACT-15`** | `actions._prep_act15` / `_exec_act15` | `test_inbound_chain_and_discrepancy_and_qc_fail`, `test_one_sku_per_bin_and_home_bin_rules` |
| **`ACT-16`** | `actions._prep_act16` / `_exec_act16` | `test_preview_lock_reject_edit_idempotency_and_rollback`, `test_stale_state_refuses_approval_and_creates_no_write`, `test_default_due_evening_clamping_and_batch_replenishment_ac12`, `test_autonomous_db_resolution_across_actions_and_batch_capacity` |
| **`ACT-17`** | `actions._prep_act17` / `_exec_act17` | `test_counts_adjust_quarantine_transfer_returns_tickets_summary_ext01` |
| **`ACT-18`** | `actions._prep_act18` / `_exec_act18` | `test_counts_adjust_quarantine_transfer_returns_tickets_summary_ext01`, `test_pick_commitment_and_adjustment_line_tables` |
| **`ACT-19`** | `actions._prep_act19` / `_exec_act19` | `test_counts_adjust_quarantine_transfer_returns_tickets_summary_ext01`, `test_compact_insights_expired_memory_and_bin_lookup_and_act19_autoresolve` |
| **`ACT-20`** | `actions._prep_act20` / `_exec_act20` | `test_counts_adjust_quarantine_transfer_returns_tickets_summary_ext01`, `test_autonomous_db_resolution_across_actions_and_batch_capacity` |
| **`ACT-21`** | `actions._prep_act21` / `_exec_act21` | `test_outbound_partial_pick_pack_load_handover`, `test_mixed_request_uj15_and_bypass_refusal_uj26` |
| **`ACT-22`** | `actions._prep_act22` / `_exec_act22` | `test_outbound_partial_pick_pack_load_handover` |
| **`ACT-23`** | `actions._prep_act23` / `_exec_act23` | `test_outbound_partial_pick_pack_load_handover` |
| **`ACT-24`** | `actions._prep_act24` / `_exec_act24` | `test_outbound_partial_pick_pack_load_handover`, `test_preview_lock_reject_edit_idempotency_and_rollback` |
| **`ACT-25`** | `actions._prep_act25` / `_exec_act25` | `test_outbound_partial_pick_pack_load_handover`, `test_pick_commitment_and_adjustment_line_tables` |
| **`ACT-26`** | `actions._prep_act26` / `_exec_act26` | `test_counts_adjust_quarantine_transfer_returns_tickets_summary_ext01` |
| **`ACT-27`** | `actions._prep_act27` / `_exec_act27` | `test_counts_adjust_quarantine_transfer_returns_tickets_summary_ext01`, `test_reassign_staff_discovery_generic_hints_and_customer_id_resolution`, `test_inbound_scope_includes_reassign_and_tool_loop_recovers_from_empty_and_schema_errors` |
| **`ACT-28`** | `actions._prep_act28` / `_exec_act28` | `test_counts_adjust_quarantine_transfer_returns_tickets_summary_ext01` |
| **`ACT-29`** | `actions._prep_act29` / `_exec_act29` | `test_inbound_chain_and_discrepancy_and_qc_fail`, `test_default_due_evening_clamping_and_batch_replenishment_ac12`, `test_outbound_partial_pick_pack_load_handover`, `test_counts_adjust_quarantine_transfer_returns_tickets_summary_ext01` |
| **`ACT-30`** | `actions._prep_act30` / `_exec_act30` | `test_counts_adjust_quarantine_transfer_returns_tickets_summary_ext01`, `test_act30_rejects_supplier_params_and_ext01_batch_handles_missing_email` |
| **`EXT-01`** | `actions._prep_ext01` / `_exec_ext01` | `test_counts_adjust_quarantine_transfer_returns_tickets_summary_ext01`, `test_act30_rejects_supplier_params_and_ext01_batch_handles_missing_email`, `test_chat_supplied_email_cannot_override_or_mutate_contacts` |
| **`BATCH`** | `actions._prep_batch` / `_exec_batch` | `test_autonomous_db_resolution_across_actions_and_batch_capacity`, `test_act30_rejects_supplier_params_and_ext01_batch_handles_missing_email`, `test_inbound_scope_exposes_outbox_and_recovers_from_misrouted_act30_batch` |

---

## 4. Mandatory Failure Scenarios Verified (§8.4)

| Failure Scenario | Verification Mechanism & Observed Outcome |
| :--- | :--- |
| **Missing / Clean / Null Data (`IC-4`)** | `INS-01` flags `expected_at IS NULL` unassessed; `INS-02` handles deleted or `0` daily plan rows without fabricating `%` (`test_missing_plan_and_zero_plan_handling`); `INS-03` isolates `cutoff_at IS NULL`; `INS-06` isolates perishable missing `expiry_date` (`v_stock_detail` holds `HOLD`) & missing `received_date`; `INS-08` marks `0` picking hours as `missing_data`; `clean` profile reports `empty` with rule explanation (`test_clean_seed_gives_empty_exception_insights`). |
| **Denied / Stale Approval & Safe Reject (`D4`, `D5`, `AC-6`, `UJ-04`, `UJ-12`, `UJ-31`)** | `test_preview_lock_reject_edit_idempotency_and_rollback` & `test_stale_state_refuses_approval_and_creates_no_write`: rejecting writes only `REJECTED` in `sys_preview`/`sys_audit` with zero business rows mutated; if stock/leave/task state changes after preview generation, `/approve` aborts inside `BEGIN IMMEDIATE`, flips `sys_preview` to `REFUSED`, and offers a `fresh_preview`. |
| **Tool Failure, Atomic Rollback & LLM Outage (`AC-8`, `UJ-11`, `UJ-27`)** | `FAIL_WRITE_AT` triggers `maybe_fail()` mid-transaction (`test_maybe_fail_rolls_back_transaction`, `test_preview_lock_reject_edit_idempotency_and_rollback`): rolls back `wms_stock` / `tms_dispatch_slot` / `task_task` atomically, logs `WRITE_FAILED`, and surfaces honest failure. In `ModelGateway` tests (`test_provider_fallback_and_total_outage_uj27`, `test_gateway_503_empty_response_failover_and_gemini_thought_signature`), `429`/`400`/`503`/empty-response failover falls back silently without leaking provider errors, total outage returns a friendly non-mutating reply, and `/api/insights/*` + `/api/records/*` remain operational. |
| **Duplicate Request & Replay Protection (`AC-7`, `UJ-10`, `UJ-29`)** | Partial unique DB indexes + `ux_preview_one_pending` + `task_outbox.dup_key` block duplicate open tasks, dock bookings, counts, adjustments, discrepancies, tickets, and daily emails (`test_act11_rejects_arrived_delivery_and_act12_conflict_guides_reassignment`). Second `POST /approve` on an already `APPROVED` preview returns idempotent `replayed: true` with original `result_ref`. `POST /messages` while `PENDING` returns HTTP `409`. |

---

## 5. Prompt, Token & Latency Telemetry (`tools/measure_tokens.py`)

Measured directly via `python tools/measure_tokens.py` on branch `rebuilding`:

### 5.1 Prompt & Tool-Schema Footprint (Compact Mode Enabled)

| Component | Char Length | Approx. Tokens (`~4 chars/tok`) |
| :--- | :---: | :---: |
| `COORDINATOR_PROMPT` | 1,477 | ~370 |
| `INSIGHTS_PROMPT` | 929 | ~233 |
| `EXECUTION_PROMPT` | 2,303 | ~576 |
| `PREVIEW_EDIT_ROUTER_PROMPT` | 572 | ~143 |
| `insights_tools` (`13` schemas) | 5,092 | ~1,273 |
| `execution_tools` (`16` schemas, unpruned max) | 11,869 | ~2,968 |
| `_format_context_block` (`5` turns + working memory) | 2,000 | ~500 |
| **Est. Coordinator turn input** | **3,537** | **~885** |
| **Est. 2-step Execution turn total input** | **38,516** | **~9,629** |

### 5.2 Live Development DB Telemetry (`backend/data/warehouse.db`)

Aggregated from untracked local `backend/data/warehouse.db` (`sys_audit`):
- **Audit event totals (`371` `AGENT_CALL`, `150` `TOOL_CALL`, `24` `PREVIEW`, `20` `APPROVED`, `20` `WRITE_OK`, `2` `REJECTED`, `1` `SUPERSEDED`, `1` `REFUSED`)**.
- **200 recent `AGENT_CALL` events (`measure_tokens.py`):**
  - `COORDINATOR`: `calls=76`, `ok=40`, `avg_latency=3,390 ms`, `max=19,875 ms`
  - `EXECUTION`: `calls=108`, `ok=97`, `avg_latency=4,194 ms`, `max=20,094 ms` (`avg_in=2,487`, `avg_out=56`)
  - `INSIGHTS`: `calls=16`, `ok=10`, `avg_latency=3,458 ms`, `max=9,094 ms` (`avg_in=2,657`, `avg_out=170`)

---

## 6. Offline Mocked Suite vs. Live Provider Disclosure

- All **56** automated `pytest` tests exercise deterministic SQL, Python domain logic, HTTP preview gates, database triggers, and LangGraph routing/failover using **mock/scripted LLM runnables** (`test_agent.py`, `test_api.py`). This keeps verification 100% reproducible, fast, and free of third-party network flakiness.
- Live free-tier LLM behavior (`openai_compat` -> Gemini -> Groq) was exercised interactively against local `backend/data/warehouse.db` (recorded in the `371` live `AGENT_CALL` audit rows), directly exposing transient `503`/empty responses and Gemini `thought_signature` edge cases that were subsequently hardened in commit `97af21e` and regression-tested offline.
