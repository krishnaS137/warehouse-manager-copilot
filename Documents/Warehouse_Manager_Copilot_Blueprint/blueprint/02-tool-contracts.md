# Tool and API contract catalogue — draft

**Status:** Phase 5 review draft, not implemented. Source: assignment PDF §§3–6; Phase 2 Requirements v1.0 §§6–10; Phase 4 handoff §§5–10; newer chat decisions. This catalogue covers 10 insights, 20 actions and EXT-01. Phase 2 owns per-activity acceptance details; Phase 4 overrides expressly stated items. The entries below describe logical capabilities, not necessarily 31 separately exposed model tools. Field names and endpoint paths are conceptual contracts, not implemented code.

## Shared envelope and rules
**Read request:** conversation context, scope WH-01, as-of time and optional period/filter. **Read response:** status `ok|empty|missing_data|error`, source/period/as_of, structured findings, code-calculated figures, missing fields, rule used and optional nonbinding suggestions. All result-list ordering and stable IDs map exactly to what is displayed; retain historical snapshot when needed. A suggestion never creates an approval-blocking preview unless the user requests an action. Resolve 'first' using most recent relevant displayed list unless user specifies another; if genuinely ambiguous clarify. Recheck current data for actions.

**Action preparation request:** operation code, conversation ID, candidate business fields, requested time, and references resolved from conversation. **Response:** `ready|needs_input|conflict|invalid|error`; ready yields a persisted preview ID, exact display/effects, warnings and structured payload; other states yield reason, missing fields, candidate alternatives or existing ref. One pending preview per conversation; no business write at preparation. Do not present warnings or quantities invented by the model.

**Decision and execution:** explicit manager UI approve/edit/reject on stored preview; user never approves via model-generated text. Edit produces superseding preview. On approval, bind exact payload, check scope and every relevant current invariant, use a single transaction for business write + approval result + audit and appropriate mock outbox, read back and respond with reference/status. Retry of same approved preview returns same result, never repeat blindly. Rejection changes no business records, may update preview/audit. State changes relevant to the action require refusal and a fresh preview if feasible. Postcommit read-back failure => retry read; unresolved outcome is unknown, not failed or successful. Only protected service may call mutating mock operations.

**Common security:** all tool input/output typed and validated in code; model-accessible tools cannot execute arbitrary SQL or bypass policy; user/tool content is untrusted; WH-01 restriction with explicit WH-02 transfer exception; invalid, missing, stale, permission, model/tool error, duplicate and outcomes are distinct. Subject to data-model issues in 01-architecture.md §12.

## Read contracts (all 10)
| ID / conceptual operation | Input beyond common envelope | Deterministic result and data | Notable checks / suggestion |
|---|---|---|---|
| INS-01 inbound_status | local date / scope | due today and overdue counts, delivery IDs, PO, supplier, ETA/status and lateness from TMS/ERP | unknown ETA listed, not invented; overdue vs arrived categories; suggest appointment, unloading or EXT-01 only when relevant |
| INS-02 daily_plan_comparison | date, default yesterday | planned and actual receipt/dispatch units and absolute/percentage variance | missing plan named; zero plan has no percentage |
| INS-03 order_risk | as-of, horizon/filter | order/cutoff/status and evidence-backed risk reasons | missing cutoff not assessed; order allocation/shortfall semantics unresolved (R1); suggest matching action |
| INS-04 sku_and_pick_bin_stock | SKU/bin/filter | on-hand, usable, held categories, open demand/reservation, available, minimum, bin and reserve figures | missing minimum and unknown expiry handled explicitly; open work visible; not automatically create preview |
| INS-05 zone_capacity | zone filter | physical occupied units, unit capacity, fill %, occupied/total bins | sellable zones and held zones separate; zero/missing capacity reported |
| INS-06 stock_age_expiry | as-of, date horizon | batch/bin/qty, receipt date, age, expiry/remaining days, slow movement flags | unknown perishable expiry or receipt dates reported; expiry boundary R2 |
| INS-07 count_discrepancies | count period/filter | latest completed count per SKU/bin, expected, counted, variance, current request ref | planned counts excluded; zero denominator handled; recommend recount or adjustment |
| INS-08 picking_performance | period, picker/shift optional | team and picker units/hours, accuracy, benchmark/prior average | no divide by zero; lines rather than units for accuracy under Phase 2; missing hours stated |
| INS-09 staffing_workload | shift/date/skill | staff and headcount, capacity, workload, utilization and leave | prevent workload double counting; unmeasured work noted; no unsupported exact free time |
| INS-10 operational_priorities | date/as-of | ranked evidence-backed risk items and source insight | missing source marked; deterministic ranking; ordinary suggestion text; no forced proposal |

## Action contracts (all 20 + extension)
The listed fields are minimum decision-driving inputs; detailed missing fields and notifications remain as in Phase 2 §§7–10. Completion is separately approved where relevant. Target keys are proposed policies requiring review, not universal duplicate rules. Approved direction: open order quantities are demand assessed deterministically, not automatically physical reservations; partial picks are allowed with actual quantities tracked, but ordinary packing and shipment handover require a fully picked order. QC-failed batches and perishable batches of unknown expiry are blocked from normal sellable putaway, picking and dispatch until resolved; expiry is valid through the local expiry date and expired on the following day. Multi-batch adjustments require verified/manager-confirmed batch quantities in the preview. Exact workflows and data changes remain to be specified.
| ID / prepare capability | Inputs and initial checks | Saved business effect only after approval | Proposed duplicate/conflict target and completion |
|---|---|---|---|
| ACT-11 inbound_appointment | delivery, dock, start/duration; valid future slot/hours and no clash | create BOOKED appointment and update delivery as appropriate; reschedule supersedes previous in same transaction | one active appointment per delivery; check dock overlap |
| ACT-12 unloading_receipt | delivery, operator, due; eligible receiving skill/shift | create UNLOADING_RECEIPT task + notification | one active unloading task per delivery; ACT-29 confirms received line quantities and creates staged stock/ledger |
| ACT-13 receipt_discrepancy | delivery/receipt line, SKU, missing/excess/damaged type, qty, notes; validate quantities | open receipt discrepancy | delivery line + discrepancy type while open; no stock movement |
| ACT-14 inspect_batch | received batch, inspector, due, reason; QC skill | quality inspection task | batch + active inspection; completion records PASS/FAIL; R2 quality handling open |
| ACT-15 putaway | SKU, qty, source staged batch(es), destination, operator, due; capacity and commitments | putaway task and lines | derive stable target policy from chosen stage/destination; close moves stock and ledger |
| ACT-16 replenishment | SKU, qty, reserve source/batches, pick destination, eligible operator, due; capacity and committed quantities | replenishment task/lines and assignee notice | pick bin + active replenishment per current requirements; show existing work and clarify update/cancel vs genuinely separate; close moves stock/ledger |
| ACT-17 cycle_count | SKU/bin/zone scope, counter, due | count task with bins and planned count records | target and overlapping zone/bin counts require policy; completion records counts, no stock change |
| ACT-18 stock_adjustment_request | latest verified count, SKU/bin/batch, reason; calculate signed variance | pending adjustment request | count ID while pending; multi-batch handling unresolved R3; fulfilment moves ledger |
| ACT-19 quarantine_or_disposal_request | SKU/batch/source/qty, disposition, reason, target bin | pending request; notify inventory controller | source/batch/type while pending subject to stock commitments; completion moves to held zone, disposal does not yet write off |
| ACT-20 stock_transfer_request | SKU/batch when known, qty, from/to bin or WH-02 | pending transfer request | source/destination/SKU with policy for legitimate splits; wh2 exception and perishable rule R4; fulfilment moves balance/ledger |
| ACT-21 pick_order | order, picker, due if needed; order status, eligibility, stock | pick task and order PICKING | one active pick per order; partial picking permitted; approved completion records actual per-line/SKU/batch/source-bin quantities as committed to order, excluding competing claims; order remains PICKING until every line fully picked, later task may pick remainder; schema and concurrency require verification |
| ACT-22 change_order_priority | order, new priority, reason | order priority plus reprioritisation record; notify picker if any | same priority => no change; approval retry keyed by preview, not order alone |
| ACT-23 pack_and_verify | picked order, packer, due if needed | packing task, order PACKING | order + active pack under current Phase 2; fully picked check including partial quantities R1 |
| ACT-24 dispatch_and_loading | order, dock, slot, carrier, loader; validate readiness, time, dock, skill | dispatch slot + loading task + notice in one transaction | active slot/order and dock-overlap; all-or-nothing; loading completion advances order |
| ACT-25 shipment_handover | order, carrier, handover reference; readiness, valid carrier/unique ref, sufficient stock | handover, DISPATCHED and stock/ledger movement in same transaction | unique order and handover reference; quantities/partial policy R1; never claim physical confirmation |
| ACT-26 returned_goods_inspection | return, SKU/qty, operator | return inspection/restock task | one open task per return under current rules; completion handles approved restock or damaged outcome |
| ACT-27 shift_coverage_or_reassign | mode plus shift/skill/headcount/reason or task/new owner | coverage request or reassigned tasks + history + notice | coverage date/shift/skill vs task assignment; staff eligible at relevant time; workload warning |
| ACT-28 safety_or_maintenance_ticket | type, equipment/zone, issue, severity, owner if needed | open ticket, assignee notice | target kind + target ID + ticket type while open; independently distinguish legitimate incidents |
| ACT-29 update_close_escalate | target ref, operation, note, owner/outcome and required completion data | task/ticket/request update + history; for completion apply declared effects atomically | validate target state, action-specific transition, no duplicate completion; CLOSE can move stock, CANCEL does not; whether cancel is supported for each target needs confirmation |
| ACT-30 daily_summary | date, recipient, calculated content | mock outbox message with exact approved contents | date + recipient, allow explicit resend; never sends externally |
| EXT-01 contact_supplier_carrier | recipient, delivery/order, purpose, full draft, verified facts | mock external outbox message | target + purpose + date; explicit resend; never sends externally; outside mandatory 30 |

### Selection and alternatives
If multiple eligible people match a partial name, select deterministically with documented workload/tie-breaker and show full name in preview. Explicit full name is not silently substituted. No eligible worker: propose next rostered qualified shift when supported, without claiming precise free time; overload warning is not a block under D9. Accepted batch rotation: eligible perishables earliest expiry first, then receipt date and stable batch ID; non-perishables oldest known receipt then batch ID. Missing facts are not invented; explicit eligible batch is respected. Exact quantities appear in the preview. Perishable unknown expiry and failed QC block unsafe use; no general expiry correction/QC release write is included initially.

## Conceptual API outline
All endpoints are draft, under local/trusted deployment; no implementation implied. Typed JSON requests/responses, consistent error codes. Conversation scope and pending-preview lock enforced server-side.
| Operation | Candidate HTTP interface | Response |
|---|---|---|
| Create/read conversation and transcript | `POST /conversations`, `GET /conversations/{id}` | conversation and ordered transcript |
| Send chat request | `POST /conversations/{id}/messages` | message, structured result/suggestion, or pending preview; reject if preview pending |
| Retrieve pending preview | `GET /conversations/{id}/preview` | exact content and status |
| Approve preview | `POST /previews/{id}/approve` | saved result/ref, stale refusal, or outcome-unknown; idempotent per preview |
| Reject preview | `POST /previews/{id}/reject` | rejected state, audit only |
| Edit preview | `POST /previews/{id}/edit` | superseded old preview and new validated draft or errors |
| Read business record | `GET /records/{kind}/{id}` | record/status (supported kinds constrained) |
| Read mock outbox/audit | `GET /outbox`, `GET /audit` | scoped records; redact secrets |
| Optional direct insights | read-only endpoint or UI control | deterministic result without model; decide scope before build |

**Approvals while provider down:** UI may call approve/reject directly; validation and execution must not need a model. A fresh preview requiring interpretation may be unavailable while both providers fail. Server enforces lock and scoped preview, not just UI.

## Traceability check
Every original assignment ID is represented above. Full requirement-to-journey-to-test-ID mapping depends on the existing Phase 2 PDF and the user's separate living spreadsheet, which was described but not provided here. This is a design mapping, not evidence of implementation or passing tests.
