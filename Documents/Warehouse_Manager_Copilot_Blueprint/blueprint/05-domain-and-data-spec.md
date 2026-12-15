# Detailed domain and data specification — review draft

**Status:** Detailed proposal for final approval; no code, schema migration, seeded data, or tests have been executed. Sources: original assignment, Phase 2 PDF, complete Phase 4 handoff and later decisions. This document overrides earlier drafts only where the user explicitly approved the underlying rule. Defaults and implementation-specific assumptions introduced below are marked **PROPOSED DEFAULT** and require final blueprint approval. All quantities are nonnegative integral eaches; timestamps are UTC instants, business dates Asia/Kolkata.

## 1. Inventory model and terminology
- `physical_on_hand`: sum of physical balances in WH-01 bins except staging, including held/non-sellable stock (Phase 4 definition); `staged` is reported separately.
- `eligible_usable`: physical units in sellable pick/reserve bins whose batch is not expired, not QC-failed/held, and has known expiry if perishable. Perishable expiry is valid through its local expiry date; expired if expiry < local business date. Other hold locations or unknown quality/expiry data are explicitly reported, never silently counted usable. Nonperishable expiry may be null.
- `open_demand`: unshipped and uncancelled order-line quantity; it is demand, not an actual physical reservation. For fully shipped-only v1 it remains the whole line until dispatch. `confirmed_picked`: actual unit commitments by order line/SKU/batch/source bin, persisted by successful approved ACT-29 pick completion. Physical quantities remain in source bin until simulated handover; no physical picking location is simulated. This is an explicit limitation. `movement_committed`: open approved source-to-destination putaway/replenishment/transfer/quarantine/disposal requests at batch/bin level. Pending **previews** do not reserve stock.
- `free_for_new_pick_or_outbound_transfer`: eligible units at batch/bin minus active outgoing movement claims minus confirmed pick claims on the same batch/bin. Do not subtract raw open demand again. For internal replenishment, protect picked claims and other movements; moving unpicked stock inside WH-01 does not reduce warehouse-level usable stock. For disposal/quarantine, apply an explicit safety-specific eligibility path, never an ordinary sellable-use rule; surface impacted demand/commitments and refuse conflicts instead of silently changing another order's claim.
- `projected_unallocated` for INS-04 is eligible usable units minus eligible already-picked claims and minus not-yet-picked open demand. Because order demand includes its already-picked amounts, this simplifies to usable minus full open demand (subject to other confirmed source removals). May be negative and means backlog, not negative physical stock. Label it projected/unallocated, not confirmed reserved. State whether open movement claims leaving WH-01 are deducted. Do not double count internal bin-to-bin movements. These are operational estimates, not guarantees.

## 2. Competing order assessment (INS-03)
**PROPOSED DEFAULT** after approved priority then earlier deadline decision:
1. Start with the current eligible stock per SKU, excluding committed outgoing WH-01 transfers or other stock removals and stock unavailable due to QC/expiry. An internal move remains warehouse stock. Treat each committed picked allocation as belonging to its own order; never offer it to another order.
2. Protect all confirmed picked quantities first. Pool remaining eligible, unclaimed warehouse stock. Sort non-dispatched/non-cancelled orders by priority `URGENT, HIGH, NORMAL, LOW`, then known dispatch cutoff ascending, unknown cutoff last, then order ID ascending. Allocate remaining stock provisionally to the unpicked remainder of each order line, SKU by SKU. State the order's demand, confirmed picked, provisional coverage and uncovered quantity. This is a read-only planning snapshot; it does not create, persist, or guarantee an allocation.
3. No cutoff means cutoff-related risk is 'not assessed'; stock insufficiency may still be reported from current data. If required stock inputs are missing/unknown, report unassessable, do not treat missing as zero. Priority update recomputes unpicked allocation only, never moves already picked commitments.
4. At actual pick-completion approval, re-read the source batch/bin, check eligibility and exclude other active claims; serialize update and create actual picked commitments in the same SQLite transaction. Provisional planning cannot itself reserve stock.
5. Late cutoff/packing/slot/shift risk conditions still follow Phase 2 INS-03, as updated by approved domain rules. Avoid comparing order demand against available after subtracting its own demand.

**Example:** usable 100, order A 60, B 60, same priority, A earlier: A provisional coverage 60 / shortage 0; B 40 / shortage 20. If 40 units already committed to B, protect B's 40 first, then allocate remaining 60 to A by priority, leaving B 20 short. Show as-of timestamp.

## 3. Partial picks and handover
Add a durable allocation/commitment record logical fields: `pick_commitment_id`, order_id + line_no, SKU, batch, source_bin, positive qty, source pick task, recorded_at and lifecycle `ACTIVE|DISPATCHED`. Any cancellation or return-to-stock release is out of scope unless separately approved. Each approved pick completion supplies actual per-line/batch/bin quantities, validates against remaining order-line quantity, source eligibility and free quantities, creates ACTIVE commitments and pick-performance events atomically. Prevent total recorded picked > order-line qty. When any line incomplete, order stays PICKING; an additional picking task can be created after earlier open task closes. Once every line is fully picked, state becomes PICKED. A failed, expired, missing or changed source prevents unsafe completion/handover, rather than swapping batches silently.

Packing requires all lines fully picked. ACT-25 requires full order readiness, unique carrier handover ref and exact approved ACTIVE commitments. In one transaction validate source qty and eligibility, deduct each recorded batch/bin quantity, write DISPATCH movement(s), mark commitments DISPATCHED, record handover, set order DISPATCHED, store preview result/audit. Do not recompute alternative batches at handover without a new preview. No partial shipment. A real picker would physically stage stock; this simulated design intentionally does not model physical staging on pick.

## 4. Quality hold and expiry
**PROPOSED DEFAULT:** Add durable batch `quality_state` (`UNASSESSED|PASS|FAIL`) or equivalent quality-inspection result with an explicit derived latest status. UNASSESSED does not automatically block stock unless policy/assignment requires inspection; FAIL blocks eligible use from the moment it is recorded. Unknown expiry on a perishable blocks eligible use. Use one definition for `usable`, tools and validation. ACT-14 completion records PASS or FAIL atomically; stock can remain in its current bin but becomes unavailable if FAIL. New conflicting inspections/invalid transitions must be checked. Explicitly no general QC-release/expiry correction tool or approved release of picked claims in v1; hold may lead to approved quarantine/disposal via ACT-19, and any further remediation requires a separately designed approved extension. If quality/expiry becomes invalid after picking, handover blocks and explains the limitation. No hidden `worldsim` bypass through normal user-facing tools.

## 5. Multi-batch adjustments and rotation
Batch selection: perishables FEFO (earliest expiry, then receipt date, then batch ID), nonperishables oldest known receipt first then batch ID. When required receipt date unknown, present missing data or ask for an explicit eligible batch; never invent ordering. For dispatch, use approved actual pick commitments rather than a fresh batch selection. For replenish select according to FEFO/FIFO after a documented deterministic source-bin ranking; explicit eligible manager choice is honored.

A verified count is per SKU/bin. Snapshot the expected quantity at the count event and its timestamp/version. Request can contain one or more batch adjustment lines with signed integer delta; line sum must equal counted minus expected. User supplies or explicitly confirms the batch breakdown. Positive adjustment requires an existing, identifiable eligible batch with known required metadata; otherwise block and report limitation. Negative change must fit per-batch physical quantity after protecting active claims. Refuse if inventory for the count scope changed since the verified count unless the resulting basis is reverified via a fresh count. Preview all lines and resulting quantities; execute request and eventual approved completion per D3/D22; actual movement only on completion. Prevent source and capacity violations atomically.

## 6. Pending task commitments and revalidation
A valid preview is not a stock commitment. On approved task creation, persist lines with batch/source/destination/qty as an active outgoing/incoming commitment. Initial checks and insertion occur within the transaction. Completion excludes the current action's own claim exactly once when evaluating free source/destination. Other pending movement and ACTIVE picked claims remain protected. Reject/cancel releases that action's claims only through a separately approved, valid action; completion consumes its own movement claim and changes balance/ledger atomically. Because Phase 2 does not define every cancellation path, use only supported transitions, documenting unavailable release paths.

## 7. Clock and event history
Eliminate dependency on a mutable singleton business date as query truth: derive one `as_of` UTC instant per request and its Asia/Kolkata business date; pass it explicitly to deterministic queries or service logic. Retain `sys_clock` only if documented as test/demo infrastructure and never shared mutable production truth. Tests inject clock; demo override is explicit and disclosed, default real clock.

Seed start-of-window opening balances, then a chronological stream of supported events and ledger movements. Preserve inventory invariants after each event, totals and timestamps for receipt/dispatch analytics. Produce ≥14 days, 15–30 SKUs, 5–10 staff, 1 managed WH, second transfer location, multiple bins/docks and realistic exceptions. Synthetic historical data should not assert a physical event without a matching supported record. First create reproducible small fixtures, then submission profile. Failed writes are injected in tests, not represented as ordinary fictional stock facts.

## 8. Conflict and target policy
`task_type + target_key` is only safe when both uniquely describe the actual conflicting work. Define canonical target plus database uniqueness for each supported case, with transaction-level checks for overlap. Input retry idempotency is per preview, separate from business overlap.
| Action | Proposed target/conflict |
|---|---|
| ACT-11 | one BOOKED appointment per delivery; dock/time overlap, insert and update paths |
| ACT-12 | one open unloading per delivery |
| ACT-13 | open delivery-line + discrepancy type; manager distinguishes new incident |
| ACT-14 | one open QC task per batch |
| ACT-15 | source staging batch + destination + scope; overlapping quantities additionally checked via commitments; no blanket uniqueness by SKU |
| ACT-16 | one open replenishment per destination picking bin, matching current Phase 2; show conflict and permit approved update/cancel if supported |
| ACT-17 | overlapping bin/SKU/zone scope must be detected by expanded target bin set, not a naïve single string |
| ACT-18 | latest completed count ID + pending adjustment; batch lines validated |
| ACT-19 | source bin/batch/request type + pending; competing stock claims checked |
| ACT-20 | source/destination/SKU + pending under current D6; quantity claims also checked |
| ACT-21 | one open picking task per order; after partial closure allow a new task for remainder |
| ACT-22 | no-change priority is no-op; idempotence tied to preview; allow later genuine reprioritisation |
| ACT-23 | one open pack task per order; two different orders are never identical merely due to SKU/worker |
| ACT-24 | one booked dispatch slot per order, dock/time overlap, one associated loading task; atomic |
| ACT-25 | one handover per order and unique carrier ref as currently designed |
| ACT-26 | one open inspection per return |
| ACT-27 | coverage date/shift/skill; reassignment validates each task and changed owner |
| ACT-28 | ticket type + target kind + target ID while open, with manager clarification for genuinely distinct incidents |
| ACT-29 | each preview/transition and entity state; updates to other tasks still allowed, no duplicate completion |
| ACT-30 | date + recipient; explicit approved resend creates new unique sequence |
| EXT-01 | business target + purpose + local date; explicit approved resend |

## 9. Approved QA limitations and questions
- Physically moving or staging picked goods is not simulated until handover; picked commitments protect the same source bin. No partial shipment, no general release/undo of picked commitments, QC fail or unknown expiry remediation, no real communications, one local trusted manager. Clearly disclose these in demo/README.
- First-party account access and model quotas are not verified. Do not represent a simulated provider as proof real routing works.
- Exact operator skill assignment and workload ranking: rank only eligible staff (skill/roster/leave), by current estimated committed task hours for relevant shift, then stable staff ID. Overload is warning only. An explicitly named full person is not silently replaced; partial-name selection is visible in preview. No exact free-minute predictions.
