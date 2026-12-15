# Phase 4 — consolidated data and seed handoff summary

**Source:** the complete Phase 4 handoff pasted by Krishna in this conversation, titled `WAREHOUSE MANAGER COPILOT: PHASE 4 HANDOFF DOCUMENT (v1.0, 9 Dec 2026)`. That source is a chat message, not a separate attached file. This summary documents the decisions and key content; it is **not a verbatim copy of the full SQL, master-data rows or seed pins**. Preserve the original handoff for exact reference. Later agreed changes in `08-decision-log.md` and `05-domain-and-data-spec.md` supersede conflicting Phase 4 rules. No schema or seed was executed.

## Domain and data baseline
One managed warehouse WH-01, WH-02 as transfer-only aggregate SKU location. Four simulated ERP/OMS, WMS, TMS/HR and task/messaging modules on one SQLite file. Fictional data, multiple zones/bins/docks, 24 SKU list (15–30 required), 10 staff (5–10 required), 14+ days and realistic exceptions. The handoff contains 24 named Indian-market SKUs, supplier/carrier contacts, 10 named staff with skills/shifts, exact bin/dock layout and seed parameters.

Main entities: SKU, batch, physical stock balance per batch/bin, inventory movement ledger, warehouse/zone/bin, transfer and adjustment/disposal requests, counts and discrepancies, delivery and lines, dock appointments, order and lines, dispatch slot/handover, staff/skills/roster/labour, tasks/lines/history/tickets/outbox, preview, audit, conversation/turn/working memory. Approval and transaction rules apply to all changes; stock creation/update generally occurs at separately approved ACT-29 completion, except ACT-25 handover.

## Original handoff's key decisions
- D1 Asia/Kolkata business date, real clock and injectable test clock; later decision prefers request-scoped date instead of global `sys_clock`.
- D2 quantities and low-stock metrics; D3 task/request creation does not change stock; D4 durable exact preview and revalidation; D5 rejection audit only; D6 explicit transfer boundary; D7 thresholds; D8 sellable zones; D9 skill/shift/leave checks, overload warning.
- D10 two shifts and skills, D11 standard rates, D12 one SKU per bin with multiple batches, D13 shared DB mock modules, D14 structured conversational memory (later extended), D15 readable references, D16 recommendations (later changed to nonblocking suggestions), D17 mock notifications, D18 operating hours, D19 putaway slotting, D20 count variance, D21 reschedule, D22 simulated task completion/ledger, D23 mock supplier/carrier extension, D24 approved completion paths and handover.
- D25 10 staff; D26 derived stock status by zone/expiry (later add durable QC/unknown eligibility as needed); D27 stock balance plus append-only ledger; D28 open order line quantities as reserved (later replaced with demand + protected picked commitments); D29 RET/HLD naming; D30 no WH-02-to-WH-01 perishable transfer without expiry; D31 reproducible data-driven profiles; D32 primary/secondary skills; D33 perishable shelf-life seed; D34 picking-bin min units.

## Phase 4 schema/reference details
The original handoff contains concrete SQL `CREATE TABLE`, indexes, triggers, views and reference inserts. Use that pasted source as the initial draft, but do not implement it uncritically: later review identified one-SKU and dock-overlap update-path gaps, batch-level picked commitments and QC state changes, per-request clock, coherent history, and SQLite-specific non-portability. `05-domain-and-data-spec.md` records the approved revised rules.

## Seed and coverage
Original seed: reproducible random seed, 21-day full/demo profile; clean and smaller test profiles; ordinary pinned data to exercise exceptions; staff/contacts/products/docks/zones; roster, batches, stock, orders, pick records/labour, deliveries, plans, counts, returns and tasks. Later-approved change: opening balance at the beginning of the window and chronological corresponding events and ledger entries; independently verify daily actuals and end balances. No seed failures or tests can be claimed until executed. Original handoff §10 contains the requirement-to-table coverage table.

## Known limitations
One trusted manager, no login, fictional data, simulated floor confirmation and no physical warehouse state, no actual supplier/carrier messages, SQLite writer limit, WH-02 aggregate-only with perishable inbound block, no general expiry correction or QC release, no partial shipment, no general release of already-picked commitments without separate design, no cold-storage zone. Explicitly mention in README/demo.
