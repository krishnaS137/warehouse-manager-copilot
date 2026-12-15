# Implementation contracts — approved blueprint baseline

**Status:** User approved blueprint directions and requested hand-written, guided implementation. This is a design specification, not executed OpenAPI or a claim that tests passed. The 31 capability catalog and action-specific rules in `02-tool-contracts.md`, data invariants in `05-domain-and-data-spec.md`, and Phase 2 PDF form part of this specification. When documents conflict, see `08-decision-log.md`.

## Boundary and value types
IDs are nonempty strings referring to existing typed entities; positive quantities are integers in eaches; date is YYYY-MM-DD, timestamps are timezone-aware UTC ISO 8601, and local business date is Asia/Kolkata. Conversation/run/preview IDs are opaque, server-assigned values. `null` means unknown or not supplied, not zero. For every resolved ID, code verifies type, existence, access scope, status and cross-reference; the model may never designate arbitrary SQL or policy overrides. Identifiers and error details in examples are fictional.

## Standard statuses
- Insight response: `ok`, `empty`, `missing_data`, `error` with `capability`, `as_of`, `period`, ordered `items`, `metrics`, `missing`, `rule_description`, `source_refs`, nonbinding `suggestions`. A partial `missing_data` response labels assessed and unassessed portions.
- Preparation response: `ready`, `needs_input`, `conflict`, `invalid`, `error`; includes message, missing fields, alternatives and existing reference when applicable; `ready` includes persisted immutable preview with exact typed payload, warning list, expected effects and content version/hash.
- Decision response: `committed`, `rejected`, `superseded`, `stale`, `invalid`, `outcome_unknown`, `error`; committed contains server-read result refs and statuses. Repeated approval returns stored committed refs. `outcome_unknown` is not proof of a DB state.

## Read contracts (inputs are optional filters unless stated)
| ID | Typed inputs | Minimum typed result |
|---|---|---|
| INS-01 | `as_of`, managed warehouse | due/overdue counts, ordered delivery_id, supplier_id, expected_at nullable, status, lateness/class; unassessable timestamps |
| INS-02 | business date | plan and actual units per receiving/dispatch; signed variance nullable, percentage nullable; missing plans/zero-denominator note |
| INS-03 | `as_of`, horizon hours | ordered order_id, deadline nullable, order status, priority, typed reasons, per-line evidence and shortage; unassessed reasons |
| INS-04 | optional sku_id / bin_id | SKU on-hand/staged/held/usable/open demand, projected unallocated, minimum nullable, pick-bin figures, active commitments and missing facts |
| INS-05 | optional zone_id | occupied units, capacity units, percentage, occupied/total bins, zone category; held separately |
| INS-06 | optional SKU/bin, `as_of` | batch, SKU, bin, qty, receipt/expiry dates nullable, age/days-left nullable and independent flags; incomplete history |
| INS-07 | interval, optional SKU/bin | latest completed expected/counted, signed difference and nullable percent, count date/operator, active adjustment refs |
| INS-08 | interval, optional picker/shift | team and picker units, logged hours, rate nullable, verified lines and errors, accuracy nullable, benchmarks |
| INS-09 | business date/shift | eligible headcount and min by skill, named leave, workload/capacity hours, nullable utilization, unmeasured inputs |
| INS-10 | `as_of` | ordered evidence-backed priority items and originating insight/record, deadline nullable, missing/unassessed sources |

## Action preparation schema catalogue
Each schema accepts `conversation_id`, `action_code`, and `requested_at` from the server context; field names below specify data to resolve, not necessarily user-supplied literal IDs. Dates, owner, notes, reason, warning and selected line fields must be shown in the preview whenever they affect the action. Every prepared operation includes reference targets and all side effects in its immutable payload. Multi-line previews distinguish valid/blocked lines; commit only explicitly previewed valid lines as one transaction, preserving Phase 2 AC-12.

| ID | Payload fields to resolve / collect | Domain effect and conflict target |
|---|---|---|
| ACT-11 | delivery_id, dock_id, start_at, end_at, reschedule_appointment_id nullable | appointment + delivery update; delivery and dock/time conflict |
| ACT-12 | delivery_id, operator_id, due_at | unloading receipt task; one open per delivery |
| ACT-13 | delivery_id, delivery_line_no, discrepancy_type, quantity, notes nullable | receipt discrepancy; delivery line/type open |
| ACT-14 | batch_id, operator_id, due_at, reason | inspection task; open per batch |
| ACT-15 | operator_id, due_at, lines[{sku_id,batch_id,quantity,source_bin_id,destination_bin_id}] | putaway task, claims for source/destination |
| ACT-16 | operator_id, due_at, lines[{sku_id,batch_id,quantity,source_bin_id,destination_pick_bin_id}] | replenishment task, claims; one open per pick bin under agreed policy |
| ACT-17 | target_kind=SKU/BIN/ZONE, target_id, operator_id, due_at, expanded_bin_ids | cycle count; detect overlapping scope |
| ACT-18 | count_id, reason, batch_changes[{batch_id,quantity_delta}], count_basis | adjustment request; latest verified count, confirmed batch changes; actual change on completion |
| ACT-19 | request_type, source_bin_id,batch_id,sku_id,quantity,reason,note nullable,target_bin_id | pending quarantine/disposal request; commit relevant capacity/stock |
| ACT-20 | transfer_type,sku_id,batch_id nullable,quantity,from_loc,to_loc | pending transfer; scope and commitment checks |
| ACT-21 | order_id,operator_id,due_at; selected pick details if fixed before completion | pick task; one open per order, actual per-line/batch/bin picked quantities supplied on approved completion |
| ACT-22 | order_id,new_priority,reason | reprioritisation; same priority no-op |
| ACT-23 | order_id,operator_id,due_at | pack task, only fully picked order |
| ACT-24 | order_id,dock_id,start_at,end_at,carrier_id,operator_id | slot + loading task in one transaction |
| ACT-25 | order_id,carrier_id,handover_reference,active_pick_commitments[] | handover and exact actual picked stock/ledger changes; no partial shipment |
| ACT-26 | return_id,sku_id,quantity,operator_id,due_at | return inspection task; completion outcome before restock |
| ACT-27 | mode=COVERAGE or REASSIGN; coverage={work_date,shift,skill,headcount,reason} or reassign={task_ids,new_owner_id,reason} | coverage request or updates, history/notifications |
| ACT-28 | ticket_type,target_kind,target_id,description,severity,owner_id | maintenance/safety ticket |
| ACT-29 | entity_type,entity_id,operation,note,new_owner_id nullable,outcome and outcome-specific fields | supported transition; completion effects in one transaction. No silent release of picked allocations or QC holds |
| ACT-30 | report_date,recipient_id,exact_subject,exact_body,resend flag | mock outbox record only |
| EXT-01 | target_id,target_type,recipient_id,purpose,exact_subject,exact_body,resend flag | mock external message record only |

`ACT-29` outcome is a discriminated typed payload: UNLOADING_RECEIPT includes received qty per line and batch/expiry facts; PUTAWAY/REPLENISH reference exact task lines; CYCLE_COUNT supplies counted per bin/SKU; QUALITY_INSPECTION supplies PASS/FAIL; PICK supplies actual per-order-line/SKU/batch/bin quantities; PACK_VERIFY/LOADING supply completed outcome; RETURN_INSPECTION supplies RESTOCK + destination or DAMAGED; transfer/adjustment/quarantine/disposal completion references validated request and exact movements. Task completion creates a new preview and independent approval, never inferred from task creation. Unknown/cancel/release operations are blocked until explicitly designed.

## API contract baseline
- `POST /conversations`: create server conversation. `GET /conversations/{id}`: transcript and state. Business access restricted to trusted single-manager deployment.
- `POST /conversations/{id}/messages`: `{message,client_request_id}` → structured assistant response/status or pending preview. Server rejects new chat while preview pending; clarification/edit allowed only by explicit safe control.
- `GET /conversations/{id}/preview`: exact stored current preview or none.
- `POST /previews/{id}/approve`: `{expected_version_or_hash,decision_id}` → decision outcome and result refs; human UI event only, server validates. `POST .../reject` same with optional reason. `POST .../edit` with typed patch returns superseding new preview or validation error.
- `GET /records/{kind}/{id}`, `/outbox`, `/audit`: typed filtered read-only results, allowlisted kinds and secrets redaction. Direct insight views may be added in outage mode but arbitrary NL is not claimed to work without AI.
- Structured errors: invalid/missing/ambiguous, not found/scoped, conflict/duplicate, stale, provider unavailable, noncommitted failure, outcome unknown; human-readable text and correlation ID. A server must enforce access/locks rather than trust the UI. Exact HTTP status mapping can be finalized with implementation.

## Runtime budget and safety
Gateway: Gemini primary, bounded transient retry and Groq fallback; free-only project/models, keys via environment, don't send real data. Provider-specific message/tool-call formatting must be reconstructed/adapted from app-owned context. Suggested configurable bounds: max 8 active reasoning steps, up to 2 total attempts per provider, 30s model timeout, 90s active-run budget; approval pause has no timer. Respect Retry-After only within active budget. Validate exact provider capability before use; budgets do not guarantee provider availability or zero bill if paid resources are configured. On provider outage keep saved records and preview approval/reject where deterministic checks are possible. No model generated content approves anything.

## Required tests and coverage
For each of 31 IDs, freeze request payload, success response, failure states, cross-reference to PDF/Phase2/Phase4 and at least one pass/fail test. Run all 30 assignment activities and EXT-01 plus shared approval, race, recovery, injection, stale, user context and provider fallback tests described in `03-phase6-plan.md`. This file is a complete logical contract catalogue at blueprint level, not generated OpenAPI, runnable code or actual evidence of passing tests. Actual result matrices and AI-usage evidence must be produced as work occurs.
