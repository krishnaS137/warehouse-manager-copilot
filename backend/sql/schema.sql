PRAGMA foreign_keys = ON;

-- ======================= SYSTEM =======================
CREATE TABLE sys_setting (key TEXT PRIMARY KEY, value TEXT NOT NULL, note TEXT);
CREATE TABLE sys_clock   (id INTEGER PRIMARY KEY CHECK (id=1), business_date TEXT NOT NULL); -- IST date, set per request
CREATE TABLE sys_counter (prefix TEXT PRIMARY KEY, next_no INTEGER NOT NULL DEFAULT 1);
-- id = prefix || '-' || printf('%06d', n). UPDATE sys_counter SET next_no=next_no+1 WHERE prefix=? RETURNING next_no-1

CREATE TABLE sys_conversation (conversation_id TEXT PRIMARY KEY, created_at TEXT NOT NULL);
CREATE TABLE sys_turn (
  conversation_id TEXT NOT NULL REFERENCES sys_conversation, turn_no INTEGER NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('MANAGER','COPILOT')), text TEXT NOT NULL, created_at TEXT NOT NULL,
  PRIMARY KEY (conversation_id, turn_no));
CREATE TABLE sys_working_memory (            -- D14: numbered latest results, current focus, pending preview
  conversation_id TEXT PRIMARY KEY REFERENCES sys_conversation, memory_json TEXT NOT NULL, updated_at TEXT NOT NULL);

CREATE TABLE sys_preview (                   -- D4: approval bound to exact content
  preview_id TEXT PRIMARY KEY,               -- PRV-
  conversation_id TEXT NOT NULL REFERENCES sys_conversation,
  action_code TEXT NOT NULL,                 -- 'ACT-16', 'EXT-01', ...
  payload_json TEXT NOT NULL, content_hash TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('PENDING','APPROVED','REJECTED','SUPERSEDED','REFUSED')),
  result_ref TEXT,                           -- reference returned on approval; repeat approve returns it, writes nothing
  correlation_id TEXT NOT NULL, created_at TEXT NOT NULL, decided_at TEXT);
CREATE UNIQUE INDEX ux_preview_one_pending ON sys_preview(conversation_id) WHERE status='PENDING';

CREATE TABLE sys_audit (                     -- AC-9 / NFR-7: agent calls, tool calls, decisions, results
  audit_id TEXT PRIMARY KEY,                 -- AUD-
  correlation_id TEXT NOT NULL, ts TEXT NOT NULL,
  actor TEXT NOT NULL CHECK (actor IN ('MANAGER','AGENT','TOOL','SYSTEM','EXTERNAL')),
  event_type TEXT NOT NULL,                  -- AGENT_CALL, TOOL_CALL, PREVIEW, APPROVED, REJECTED, REFUSED, WRITE_OK, WRITE_FAILED, ...
  entity_ref TEXT, detail_json TEXT);
CREATE INDEX ix_audit_corr ON sys_audit(correlation_id);

-- ======================= HR =======================
CREATE TABLE hr_shift (shift_code TEXT PRIMARY KEY, start_time TEXT NOT NULL, end_time TEXT NOT NULL,
  productive_hours REAL NOT NULL CHECK (productive_hours>0));
CREATE TABLE hr_skill (skill TEXT PRIMARY KEY);
CREATE TABLE hr_staff (
  staff_id TEXT PRIMARY KEY,                 -- EMP-01..
  full_name TEXT NOT NULL, shift_code TEXT NOT NULL REFERENCES hr_shift,   -- default shift
  weekly_off_dow INTEGER CHECK (weekly_off_dow BETWEEN 0 AND 6),           -- 0=Mon
  active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE hr_staff_skill (
  staff_id TEXT NOT NULL REFERENCES hr_staff, skill TEXT NOT NULL REFERENCES hr_skill,
  is_primary INTEGER NOT NULL DEFAULT 0 CHECK (is_primary IN (0,1)),       -- primary skill gets the person's hours
  PRIMARY KEY (staff_id, skill));
CREATE UNIQUE INDEX ux_one_primary_skill ON hr_staff_skill(staff_id) WHERE is_primary=1;
CREATE TABLE hr_roster (                     -- one row per person per date; no row = not scheduled
  staff_id TEXT NOT NULL REFERENCES hr_staff, work_date TEXT NOT NULL,
  shift_code TEXT NOT NULL REFERENCES hr_shift,
  status TEXT NOT NULL CHECK (status IN ('ON_SHIFT','LEAVE','OFF')),
  PRIMARY KEY (staff_id, work_date));
CREATE TABLE hr_min_headcount (shift_code TEXT NOT NULL REFERENCES hr_shift, skill TEXT NOT NULL REFERENCES hr_skill,
  min_count INTEGER NOT NULL CHECK (min_count>=0), PRIMARY KEY (shift_code, skill));
CREATE TABLE hr_labour_log (                 -- INS-08 denominator: hours actually logged on an activity
  staff_id TEXT NOT NULL REFERENCES hr_staff, work_date TEXT NOT NULL,
  activity TEXT NOT NULL,                    -- a task_type
  hours_logged REAL NOT NULL CHECK (hours_logged>=0), PRIMARY KEY (staff_id, work_date, activity));
CREATE TABLE hr_coverage_request (           -- ACT-27 COVERAGE
  cov_id TEXT PRIMARY KEY, work_date TEXT NOT NULL, shift_code TEXT NOT NULL REFERENCES hr_shift,
  skill TEXT NOT NULL REFERENCES hr_skill, headcount INTEGER NOT NULL CHECK (headcount>0), reason TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('PENDING','FULFILLED','REJECTED','CANCELLED')),
  created_at TEXT NOT NULL, closed_at TEXT);
CREATE UNIQUE INDEX ux_cov_open ON hr_coverage_request(work_date, shift_code, skill) WHERE status='PENDING';

-- ======================= TMS =======================
CREATE TABLE tms_contact (
  contact_id TEXT PRIMARY KEY,               -- SUP-01, CAR-01, OPS-01
  kind TEXT NOT NULL CHECK (kind IN ('SUPPLIER','CARRIER','OPS_MANAGER')),
  name TEXT NOT NULL, contact_person TEXT, email TEXT);                    -- email NULL allowed (EXT-01 refuses)
CREATE TABLE tms_dock (dock_id TEXT PRIMARY KEY, direction TEXT NOT NULL CHECK (direction IN ('INBOUND','OUTBOUND')),
  active INTEGER NOT NULL DEFAULT 1);

-- ======================= ERP/OMS =======================
CREATE TABLE erp_customer (customer_id TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE erp_purchase_order (po_id TEXT PRIMARY KEY, supplier_id TEXT NOT NULL REFERENCES tms_contact, created_date TEXT NOT NULL);
CREATE TABLE erp_order (
  order_id TEXT PRIMARY KEY,                 -- SO-
  customer_id TEXT NOT NULL REFERENCES erp_customer, created_at TEXT NOT NULL,
  cutoff_at TEXT,                            -- NULL => 'not assessed' (INS-03)
  priority TEXT NOT NULL DEFAULT 'NORMAL' CHECK (priority IN ('LOW','NORMAL','HIGH','URGENT')),
  status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','PICKING','PICKED','PACKING','PACKED','LOADED','DISPATCHED','CANCELLED')),
  dispatched_at TEXT);
CREATE INDEX ix_order_status ON erp_order(status, cutoff_at);
CREATE TABLE erp_order_line (order_id TEXT NOT NULL REFERENCES erp_order, line_no INTEGER NOT NULL,
  sku_id TEXT NOT NULL REFERENCES wms_sku, qty INTEGER NOT NULL CHECK (qty>0), PRIMARY KEY (order_id, line_no));
CREATE TABLE erp_daily_plan (plan_date TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('RECEIVING','DISPATCH')),
  planned_units INTEGER NOT NULL CHECK (planned_units>=0), PRIMARY KEY (plan_date, kind));  -- no row = plan missing
CREATE TABLE erp_reprioritisation (rpr_id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES erp_order,
  old_priority TEXT NOT NULL, new_priority TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL);

CREATE TABLE tms_delivery (
  delivery_id TEXT PRIMARY KEY,              -- DLV-
  po_id TEXT NOT NULL REFERENCES erp_purchase_order, supplier_id TEXT NOT NULL REFERENCES tms_contact,
  expected_at TEXT,                          -- NULL => listed separately in INS-01
  status TEXT NOT NULL CHECK (status IN ('EXPECTED','SCHEDULED','ARRIVED','UNLOADING','RECEIVED','PARTIAL','CANCELLED')),
  arrived_at TEXT, received_at TEXT);
CREATE INDEX ix_delivery_status ON tms_delivery(status, expected_at);
CREATE TABLE tms_delivery_line (
  delivery_id TEXT NOT NULL REFERENCES tms_delivery, line_no INTEGER NOT NULL,
  sku_id TEXT NOT NULL REFERENCES wms_sku, expected_qty INTEGER NOT NULL CHECK (expected_qty>0),
  expiry_date TEXT,                          -- from the supplier's advance notice; becomes the batch expiry
  received_qty INTEGER CHECK (received_qty>=0), batch_id TEXT REFERENCES wms_batch,   -- set when receipt is closed
  PRIMARY KEY (delivery_id, line_no));
CREATE TABLE tms_appointment (
  apt_id TEXT PRIMARY KEY, delivery_id TEXT NOT NULL REFERENCES tms_delivery, dock_id TEXT NOT NULL REFERENCES tms_dock,
  start_at TEXT NOT NULL, end_at TEXT NOT NULL CHECK (end_at>start_at),
  status TEXT NOT NULL CHECK (status IN ('BOOKED','RESCHEDULED','CANCELLED','COMPLETED')), created_at TEXT NOT NULL);
CREATE UNIQUE INDEX ux_apt_one_booked ON tms_appointment(delivery_id) WHERE status='BOOKED';
CREATE TRIGGER trg_apt_clash BEFORE INSERT ON tms_appointment
WHEN NEW.status='BOOKED' AND EXISTS (SELECT 1 FROM tms_appointment a WHERE a.dock_id=NEW.dock_id
     AND a.status='BOOKED' AND a.start_at<NEW.end_at AND a.end_at>NEW.start_at)
BEGIN SELECT RAISE(ABORT,'dock clash'); END;   -- reschedule: mark old RESCHEDULED first, then insert new, same transaction
CREATE TABLE tms_dispatch_slot (
  dsp_id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES erp_order, dock_id TEXT NOT NULL REFERENCES tms_dock,
  carrier_id TEXT NOT NULL REFERENCES tms_contact, start_at TEXT NOT NULL, end_at TEXT NOT NULL CHECK (end_at>start_at),
  status TEXT NOT NULL CHECK (status IN ('BOOKED','CANCELLED','COMPLETED')), created_at TEXT NOT NULL);
CREATE UNIQUE INDEX ux_slot_one_booked ON tms_dispatch_slot(order_id) WHERE status='BOOKED';
CREATE TRIGGER trg_slot_clash BEFORE INSERT ON tms_dispatch_slot
WHEN NEW.status='BOOKED' AND EXISTS (SELECT 1 FROM tms_dispatch_slot a WHERE a.dock_id=NEW.dock_id
     AND a.status='BOOKED' AND a.start_at<NEW.end_at AND a.end_at>NEW.start_at)
BEGIN SELECT RAISE(ABORT,'dock clash'); END;
CREATE TABLE tms_handover (hov_id TEXT PRIMARY KEY, order_id TEXT NOT NULL UNIQUE REFERENCES erp_order,
  carrier_id TEXT NOT NULL REFERENCES tms_contact, reference_no TEXT NOT NULL UNIQUE,   -- shipment reference given by the manager
  handed_over_at TEXT NOT NULL, created_at TEXT NOT NULL);

-- ======================= WMS =======================
CREATE TABLE wms_warehouse (wh_id TEXT PRIMARY KEY, name TEXT NOT NULL, is_managed INTEGER NOT NULL);
CREATE TABLE wms_zone_type (
  zone_type TEXT PRIMARY KEY,
  counts_in_fullness INTEGER NOT NULL,       -- D8
  stock_class TEXT NOT NULL CHECK (stock_class IN ('AVAILABLE','STAGED','QUARANTINED','DAMAGED','RETURN_PENDING','HOLD','NONE')));
CREATE TABLE wms_zone (zone_code TEXT PRIMARY KEY, wh_id TEXT NOT NULL REFERENCES wms_warehouse,
  name TEXT NOT NULL, zone_type TEXT NOT NULL REFERENCES wms_zone_type);
CREATE TABLE wms_sku (
  sku_id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL,
  is_perishable INTEGER NOT NULL CHECK (is_perishable IN (0,1)),
  min_level INTEGER CHECK (min_level>=0),    -- NULL => stock-out check only (INS-04)
  primary_supplier_id TEXT REFERENCES tms_contact);
CREATE TABLE wms_bin (
  bin_id TEXT PRIMARY KEY, zone_code TEXT NOT NULL REFERENCES wms_zone,
  capacity_units INTEGER NOT NULL CHECK (capacity_units>0),
  home_sku_id TEXT REFERENCES wms_sku,       -- pick bins only: the SKU's home bin (D19)
  min_units INTEGER CHECK (min_units>=0),    -- pick bins only: below this the bin is "low"
  active INTEGER NOT NULL DEFAULT 1);
CREATE UNIQUE INDEX ux_home_bin ON wms_bin(home_sku_id) WHERE home_sku_id IS NOT NULL;
CREATE TABLE wms_equipment (equipment_id TEXT PRIMARY KEY, equipment_type TEXT NOT NULL, name TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE wms_batch (
  batch_id TEXT PRIMARY KEY,                 -- LOT-yymmdd-nn
  sku_id TEXT NOT NULL REFERENCES wms_sku, received_date TEXT,   -- NULL => not assessed for ageing
  expiry_date TEXT);                          -- NULL for non-perishables; NULL on a perishable = data gap
CREATE TABLE wms_stock (                     -- current balance, one row per batch per bin
  batch_id TEXT NOT NULL REFERENCES wms_batch, bin_id TEXT NOT NULL REFERENCES wms_bin,
  qty INTEGER NOT NULL CHECK (qty>=0), PRIMARY KEY (batch_id, bin_id));
CREATE INDEX ix_stock_bin ON wms_stock(bin_id);
CREATE TRIGGER trg_stock_sku_bin BEFORE INSERT ON wms_stock                 -- D12: one SKU per bin; pick bin = home SKU
WHEN EXISTS (SELECT 1 FROM wms_batch nb WHERE nb.batch_id=NEW.batch_id AND (
       EXISTS (SELECT 1 FROM wms_stock s JOIN wms_batch ob ON ob.batch_id=s.batch_id
               WHERE s.bin_id=NEW.bin_id AND s.qty>0 AND ob.sku_id<>nb.sku_id)
    OR EXISTS (SELECT 1 FROM wms_bin w WHERE w.bin_id=NEW.bin_id AND w.home_sku_id IS NOT NULL AND w.home_sku_id<>nb.sku_id)))
BEGIN SELECT RAISE(ABORT,'bin holds a different SKU'); END;
CREATE TRIGGER trg_stock_cap_ins AFTER INSERT ON wms_stock
WHEN (SELECT SUM(qty) FROM wms_stock WHERE bin_id=NEW.bin_id) > (SELECT capacity_units FROM wms_bin WHERE bin_id=NEW.bin_id)
BEGIN SELECT RAISE(ABORT,'bin capacity exceeded'); END;
CREATE TRIGGER trg_stock_cap_upd AFTER UPDATE OF qty ON wms_stock
WHEN (SELECT SUM(qty) FROM wms_stock WHERE bin_id=NEW.bin_id) > (SELECT capacity_units FROM wms_bin WHERE bin_id=NEW.bin_id)
BEGIN SELECT RAISE(ABORT,'bin capacity exceeded'); END;
CREATE TABLE wms_wh2_stock (sku_id TEXT PRIMARY KEY REFERENCES wms_sku, qty INTEGER NOT NULL CHECK (qty>=0));  -- D6: per SKU only

CREATE TABLE wms_movement (                  -- append-only stock ledger
  movement_id TEXT PRIMARY KEY,              -- MOV-
  movement_type TEXT NOT NULL CHECK (movement_type IN ('OPENING','RECEIPT','PUTAWAY','REPLENISH','RETURN_IN','RETURN_RESTOCK',
     'TRANSFER_BIN','TRANSFER_OUT','TRANSFER_IN','ADJUSTMENT','QUARANTINE','DISPOSAL','DISPATCH')),
  sku_id TEXT NOT NULL REFERENCES wms_sku, batch_id TEXT REFERENCES wms_batch,
  from_loc TEXT NOT NULL, to_loc TEXT NOT NULL,   -- a bin_id, or 'EXT' (outside the system), or 'WH-02'
  qty INTEGER NOT NULL CHECK (qty>0), source_ref TEXT, correlation_id TEXT NOT NULL, created_at TEXT NOT NULL,
  CHECK (from_loc<>to_loc),
  CHECK (batch_id IS NOT NULL OR from_loc='WH-02' OR to_loc='WH-02'));
CREATE INDEX ix_mov_sku ON wms_movement(sku_id);
CREATE INDEX ix_mov_src ON wms_movement(source_ref);

CREATE TABLE wms_count (
  cnt_id TEXT PRIMARY KEY, bin_id TEXT NOT NULL REFERENCES wms_bin, sku_id TEXT NOT NULL REFERENCES wms_sku,
  expected_qty INTEGER NOT NULL CHECK (expected_qty>=0),    -- system quantity when the count was created (M2)
  counted_qty INTEGER CHECK (counted_qty>=0), status TEXT NOT NULL CHECK (status IN ('PLANNED','COMPLETED')),
  task_id TEXT REFERENCES task_task, counted_by TEXT REFERENCES hr_staff, created_at TEXT NOT NULL, completed_at TEXT,
  CHECK ((status='COMPLETED') = (counted_qty IS NOT NULL)));
CREATE UNIQUE INDEX ux_count_open ON wms_count(bin_id) WHERE status='PLANNED';
CREATE TABLE wms_discrepancy (
  dsc_id TEXT PRIMARY KEY, delivery_id TEXT NOT NULL, line_no INTEGER NOT NULL,
  disc_type TEXT NOT NULL CHECK (disc_type IN ('MISSING','EXCESS','DAMAGED')), qty INTEGER NOT NULL CHECK (qty>0),
  notes TEXT, status TEXT NOT NULL CHECK (status IN ('OPEN','RESOLVED')), created_at TEXT NOT NULL,
  FOREIGN KEY (delivery_id, line_no) REFERENCES tms_delivery_line);
CREATE UNIQUE INDEX ux_dsc_open ON wms_discrepancy(delivery_id, line_no, disc_type) WHERE status='OPEN';
CREATE TABLE wms_adjustment_request (
  adj_id TEXT PRIMARY KEY, cnt_id TEXT NOT NULL REFERENCES wms_count, bin_id TEXT NOT NULL REFERENCES wms_bin,
  sku_id TEXT NOT NULL REFERENCES wms_sku, batch_id TEXT NOT NULL REFERENCES wms_batch,
  qty_change INTEGER NOT NULL CHECK (qty_change<>0),        -- counted minus expected, by code
  reason TEXT NOT NULL, status TEXT NOT NULL CHECK (status IN ('PENDING','FULFILLED','REJECTED','CANCELLED')),
  created_at TEXT NOT NULL, closed_at TEXT);
CREATE UNIQUE INDEX ux_adj_open ON wms_adjustment_request(cnt_id) WHERE status='PENDING';
CREATE TABLE wms_disposal_request (
  qdr_id TEXT PRIMARY KEY, request_type TEXT NOT NULL CHECK (request_type IN ('QUARANTINE','DISPOSAL')),
  bin_id TEXT NOT NULL REFERENCES wms_bin, batch_id TEXT NOT NULL REFERENCES wms_batch, sku_id TEXT NOT NULL REFERENCES wms_sku,
  qty INTEGER NOT NULL CHECK (qty>0), reason TEXT NOT NULL CHECK (reason IN ('EXPIRED','DAMAGED','QUALITY_FAIL','OTHER')),
  note TEXT, target_bin_id TEXT NOT NULL REFERENCES wms_bin,   -- bin in quarantine or damaged zone, reserved at creation
  status TEXT NOT NULL CHECK (status IN ('PENDING','FULFILLED','REJECTED','CANCELLED')), created_at TEXT NOT NULL, closed_at TEXT);
CREATE UNIQUE INDEX ux_qdr_open ON wms_disposal_request(bin_id, batch_id, request_type) WHERE status='PENDING';
CREATE TABLE wms_transfer_request (
  trf_id TEXT PRIMARY KEY, transfer_type TEXT NOT NULL CHECK (transfer_type IN ('BIN_TO_BIN','TO_WH02','FROM_WH02')),
  sku_id TEXT NOT NULL REFERENCES wms_sku, batch_id TEXT REFERENCES wms_batch,   -- NULL for FROM_WH02
  qty INTEGER NOT NULL CHECK (qty>0), from_loc TEXT NOT NULL, to_loc TEXT NOT NULL,   -- bin_id or 'WH-02'
  status TEXT NOT NULL CHECK (status IN ('PENDING','FULFILLED','REJECTED','CANCELLED')), created_at TEXT NOT NULL, closed_at TEXT,
  CHECK (from_loc<>to_loc));
CREATE UNIQUE INDEX ux_trf_open ON wms_transfer_request(from_loc, to_loc, sku_id) WHERE status='PENDING';
CREATE TABLE wms_return (
  rtn_id TEXT PRIMARY KEY, order_id TEXT NOT NULL REFERENCES erp_order, sku_id TEXT NOT NULL REFERENCES wms_sku,
  batch_id TEXT NOT NULL REFERENCES wms_batch, qty INTEGER NOT NULL CHECK (qty>0),
  reason TEXT NOT NULL CHECK (reason IN ('DAMAGED','WRONG_ITEM','CUSTOMER_CHANGED_MIND','OTHER')),
  status TEXT NOT NULL CHECK (status IN ('RECEIVED','CLOSED')), returned_at TEXT NOT NULL);
CREATE TABLE wms_pick_line (                 -- picking events: slow-moving (last pick per SKU) and INS-08 numerators
  pick_id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT NOT NULL REFERENCES erp_order, line_no INTEGER NOT NULL,
  sku_id TEXT NOT NULL REFERENCES wms_sku, staff_id TEXT NOT NULL REFERENCES hr_staff,
  qty INTEGER NOT NULL CHECK (qty>0), picked_at TEXT NOT NULL, is_error INTEGER NOT NULL DEFAULT 0 CHECK (is_error IN (0,1)));
CREATE INDEX ix_pick_sku ON wms_pick_line(sku_id, picked_at);
CREATE INDEX ix_pick_staff ON wms_pick_line(staff_id, picked_at);

-- ======================= TASK DESK =======================
CREATE TABLE task_type_ref (task_type TEXT PRIMARY KEY, skill TEXT NOT NULL REFERENCES hr_skill,
  work_unit TEXT NOT NULL, rate_per_hour REAL NOT NULL CHECK (rate_per_hour>0));          -- D11 standard rates
CREATE TABLE task_task (
  task_id TEXT PRIMARY KEY,                  -- TSK-
  task_type TEXT NOT NULL REFERENCES task_type_ref, title TEXT NOT NULL,
  owner_id TEXT NOT NULL REFERENCES hr_staff,
  priority TEXT NOT NULL DEFAULT 'NORMAL' CHECK (priority IN ('LOW','NORMAL','HIGH','URGENT')),
  due_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','IN_PROGRESS','BLOCKED','DONE','CANCELLED')),
  work_units REAL NOT NULL CHECK (work_units>=0),        -- hours = work_units / rate_per_hour
  linked_ref TEXT,                           -- delivery, order, batch, return or zone this task is about
  target_key TEXT NOT NULL,                  -- duplicate-blocking key, e.g. delivery id, bin id, order id
  outcome_json TEXT, created_by TEXT NOT NULL, created_at TEXT NOT NULL, closed_at TEXT);
CREATE UNIQUE INDEX ux_task_open_target ON task_task(task_type, target_key) WHERE status IN ('OPEN','IN_PROGRESS','BLOCKED');
CREATE INDEX ix_task_owner ON task_task(owner_id, status, due_at);
CREATE TABLE task_line (                     -- what a task moves: putaway and replenishment lines
  task_id TEXT NOT NULL REFERENCES task_task, line_no INTEGER NOT NULL,
  sku_id TEXT NOT NULL REFERENCES wms_sku, batch_id TEXT NOT NULL REFERENCES wms_batch,
  qty INTEGER NOT NULL CHECK (qty>0), from_loc TEXT NOT NULL, to_loc TEXT NOT NULL, PRIMARY KEY (task_id, line_no));
CREATE TABLE task_ticket (
  tkt_id TEXT PRIMARY KEY, ticket_type TEXT NOT NULL CHECK (ticket_type IN ('MAINTENANCE','SAFETY')),
  target_kind TEXT NOT NULL CHECK (target_kind IN ('EQUIPMENT','ZONE')), target_id TEXT NOT NULL,
  severity TEXT NOT NULL CHECK (severity IN ('LOW','MEDIUM','HIGH','CRITICAL')),
  status TEXT NOT NULL CHECK (status IN ('OPEN','IN_PROGRESS','ESCALATED','RESOLVED','CLOSED')),
  owner_id TEXT NOT NULL REFERENCES hr_staff, description TEXT NOT NULL, created_at TEXT NOT NULL, closed_at TEXT);
CREATE UNIQUE INDEX ux_ticket_open ON task_ticket(ticket_type, target_id) WHERE status IN ('OPEN','IN_PROGRESS','ESCALATED');
CREATE TABLE task_history (                  -- append-only notes for any task, ticket or request (ACT-29)
  history_id INTEGER PRIMARY KEY AUTOINCREMENT, entity_ref TEXT NOT NULL, note TEXT,
  old_status TEXT, new_status TEXT, old_owner TEXT, new_owner TEXT, correlation_id TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE INDEX ix_hist_ref ON task_history(entity_ref);
CREATE TABLE task_outbox (                   -- assignee notices, daily summary, supplier/carrier messages
  msg_id TEXT PRIMARY KEY, msg_kind TEXT NOT NULL CHECK (msg_kind IN ('ASSIGNEE_NOTICE','DAILY_SUMMARY','EXTERNAL')),
  recipient_id TEXT NOT NULL,                -- hr_staff.staff_id or tms_contact.contact_id
  subject TEXT NOT NULL, body TEXT NOT NULL, linked_ref TEXT, purpose TEXT,
  dup_key TEXT UNIQUE,                       -- e.g. 'SUMMARY|2026-12-09|OPS-01', 'EXT|DLV-000412|LATE_FOLLOWUP|2026-12-09'; resend adds '|r2'
  status TEXT NOT NULL CHECK (status IN ('SENT')), correlation_id TEXT NOT NULL, created_at TEXT NOT NULL);

-- ======================= APPEND-ONLY GUARDS =======================
CREATE TRIGGER trg_audit_ro_u BEFORE UPDATE ON sys_audit      BEGIN SELECT RAISE(ABORT,'append-only'); END;
CREATE TRIGGER trg_audit_ro_d BEFORE DELETE ON sys_audit      BEGIN SELECT RAISE(ABORT,'append-only'); END;
CREATE TRIGGER trg_mov_ro_u   BEFORE UPDATE ON wms_movement   BEGIN SELECT RAISE(ABORT,'append-only'); END;
CREATE TRIGGER trg_mov_ro_d   BEFORE DELETE ON wms_movement   BEGIN SELECT RAISE(ABORT,'append-only'); END;
CREATE TRIGGER trg_hist_ro_u  BEFORE UPDATE ON task_history   BEGIN SELECT RAISE(ABORT,'append-only'); END;
CREATE TRIGGER trg_hist_ro_d  BEFORE DELETE ON task_history   BEGIN SELECT RAISE(ABORT,'append-only'); END;

-- every unit in WH-01 with its derived status. Status = where it sits + expiry (no status column anywhere)
CREATE VIEW v_stock_detail AS
SELECT s.bin_id, s.batch_id, b.sku_id, s.qty, b.received_date, b.expiry_date, z.zone_code, z.zone_type,
  CASE WHEN t.stock_class='AVAILABLE' AND b.expiry_date IS NOT NULL
            AND b.expiry_date < (SELECT business_date FROM sys_clock) THEN 'EXPIRED' ELSE t.stock_class END AS stock_status
FROM wms_stock s JOIN wms_batch b ON b.batch_id=s.batch_id JOIN wms_bin n ON n.bin_id=s.bin_id
JOIN wms_zone z ON z.zone_code=n.zone_code JOIN wms_zone_type t ON t.zone_type=z.zone_type
WHERE s.qty>0 AND z.wh_id='WH-01';

CREATE VIEW v_reserved AS                      -- reservations = open order lines
SELECT l.sku_id, SUM(l.qty) AS reserved FROM erp_order_line l JOIN erp_order o ON o.order_id=l.order_id
WHERE o.status NOT IN ('DISPATCHED','CANCELLED') GROUP BY l.sku_id;

CREATE VIEW v_sku_stock AS                     -- INS-04 core. on_hand excludes STAGED (received, not yet put away)
WITH a AS (SELECT sku_id,
  SUM(CASE WHEN stock_status<>'STAGED' THEN qty ELSE 0 END) AS on_hand,
  SUM(CASE WHEN stock_status='AVAILABLE' THEN qty ELSE 0 END) AS usable,
  SUM(CASE WHEN stock_status='EXPIRED' THEN qty ELSE 0 END) AS expired,
  SUM(CASE WHEN stock_status='QUARANTINED' THEN qty ELSE 0 END) AS quarantined,
  SUM(CASE WHEN stock_status='DAMAGED' THEN qty ELSE 0 END) AS damaged,
  SUM(CASE WHEN stock_status='RETURN_PENDING' THEN qty ELSE 0 END) AS return_pending,
  SUM(CASE WHEN stock_status='HOLD' THEN qty ELSE 0 END) AS on_hold,
  SUM(CASE WHEN stock_status='STAGED' THEN qty ELSE 0 END) AS staged
  FROM v_stock_detail GROUP BY sku_id)
SELECT k.sku_id, k.name, k.min_level,
  COALESCE(a.on_hand,0) on_hand, COALESCE(a.usable,0) usable, COALESCE(a.expired,0) expired,
  COALESCE(a.quarantined,0) quarantined, COALESCE(a.damaged,0) damaged, COALESCE(a.return_pending,0) return_pending,
  COALESCE(a.on_hold,0) on_hold, COALESCE(a.staged,0) staged, COALESCE(r.reserved,0) reserved,
  COALESCE(a.usable,0)-COALESCE(r.reserved,0) AS available,
  CASE WHEN COALESCE(a.usable,0)-COALESCE(r.reserved,0) <= 0
         OR (k.min_level IS NOT NULL AND COALESCE(a.usable,0)-COALESCE(r.reserved,0) < k.min_level)
       THEN 1 ELSE 0 END AS is_low
FROM wms_sku k LEFT JOIN a ON a.sku_id=k.sku_id LEFT JOIN v_reserved r ON r.sku_id=k.sku_id;

CREATE VIEW v_bin_load AS
SELECT b.bin_id, b.zone_code, z.zone_type, b.capacity_units, b.home_sku_id, b.min_units,
  COALESCE(SUM(s.qty),0) AS units, b.capacity_units-COALESCE(SUM(s.qty),0) AS free_units
FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code LEFT JOIN wms_stock s ON s.bin_id=b.bin_id
WHERE b.active=1 AND z.wh_id='WH-01' GROUP BY b.bin_id;

CREATE VIEW v_zone_fill AS                     -- INS-05. counts_in_fullness=0 zones are the "held" list
SELECT l.zone_code, l.zone_type, t.counts_in_fullness, SUM(l.capacity_units) AS capacity_units, SUM(l.units) AS units,
  ROUND(100.0*SUM(l.units)/SUM(l.capacity_units),1) AS fill_pct,
  SUM(CASE WHEN l.units>0 THEN 1 ELSE 0 END) AS bins_occupied, COUNT(*) AS bins_total
FROM v_bin_load l JOIN wms_zone_type t ON t.zone_type=l.zone_type GROUP BY l.zone_code;

CREATE VIEW v_pick_bin_status AS               -- INS-04 pick-bin half. Low = usable_qty < min_units (app also nets open replenishments)
SELECT b.bin_id, b.home_sku_id AS sku_id, b.capacity_units, b.min_units,
  COALESCE((SELECT SUM(d.qty) FROM v_stock_detail d WHERE d.bin_id=b.bin_id AND d.stock_status='AVAILABLE'),0) AS usable_qty,
  COALESCE((SELECT SUM(d.qty) FROM v_stock_detail d WHERE d.sku_id=b.home_sku_id AND d.zone_type='RESERVE' AND d.stock_status='AVAILABLE'),0) AS usable_reserve_qty
FROM wms_bin b JOIN wms_zone z ON z.zone_code=b.zone_code WHERE z.zone_type='PICK' AND b.active=1;

CREATE VIEW v_commitment AS                    -- open work that will move stock; subtract from free source / free room
SELECT 'TASK' AS kind, t.task_id AS ref, l.sku_id, l.batch_id, l.from_loc, l.to_loc, l.qty
  FROM task_task t JOIN task_line l ON l.task_id=t.task_id
  WHERE t.task_type IN ('PUTAWAY','REPLENISH') AND t.status IN ('OPEN','IN_PROGRESS','BLOCKED')
UNION ALL SELECT 'TRANSFER', trf_id, sku_id, batch_id, from_loc, to_loc, qty FROM wms_transfer_request WHERE status='PENDING'
UNION ALL SELECT 'DISPOSAL', qdr_id, sku_id, batch_id, bin_id, target_bin_id, qty FROM wms_disposal_request WHERE status='PENDING';

CREATE VIEW v_shift_skill_staff AS             -- INS-09. headcount = anyone on shift holding the skill (eligibility);
SELECT r.work_date, r.shift_code, k.skill,     -- primary_hours = capacity (a person's hours count once, under their primary skill)
  COUNT(*) AS available_headcount,
  SUM(CASE WHEN k.is_primary=1 THEN h.productive_hours ELSE 0 END) AS primary_hours
FROM hr_roster r JOIN hr_staff_skill k ON k.staff_id=r.staff_id JOIN hr_shift h ON h.shift_code=r.shift_code
WHERE r.status='ON_SHIFT' GROUP BY r.work_date, r.shift_code, k.skill;

CREATE VIEW v_ledger_balance AS                -- NFR-13: must equal wms_stock exactly
SELECT batch_id, loc, SUM(delta) AS qty FROM (
  SELECT batch_id, to_loc AS loc, qty AS delta FROM wms_movement
  UNION ALL SELECT batch_id, from_loc, -qty FROM wms_movement)
WHERE loc NOT IN ('EXT','WH-02') GROUP BY batch_id, loc HAVING SUM(delta)<>0;
