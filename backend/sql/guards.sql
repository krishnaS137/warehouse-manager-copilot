-- Update-path guards (review item R5). schema.sql only guards INSERTs; these
-- stop UPDATEs from bypassing the same rules. Loaded after schema.sql.

-- A stock row's identity never changes; quantities may (capacity trigger covers qty).
CREATE TRIGGER trg_stock_key_immutable BEFORE UPDATE OF batch_id, bin_id ON wms_stock
BEGIN SELECT RAISE(ABORT,'stock row key is immutable'); END;

-- Inbound appointments use INBOUND docks, dispatch slots use OUTBOUND docks.
CREATE TRIGGER trg_apt_dock_dir BEFORE INSERT ON tms_appointment
WHEN (SELECT direction FROM tms_dock WHERE dock_id=NEW.dock_id) <> 'INBOUND'
BEGIN SELECT RAISE(ABORT,'appointment needs an inbound dock'); END;
CREATE TRIGGER trg_slot_dock_dir BEFORE INSERT ON tms_dispatch_slot
WHEN (SELECT direction FROM tms_dock WHERE dock_id=NEW.dock_id) <> 'OUTBOUND'
BEGIN SELECT RAISE(ABORT,'dispatch slot needs an outbound dock'); END;

-- Booked times never move in place; reschedule = mark old RESCHEDULED, insert new (D21).
CREATE TRIGGER trg_apt_no_move BEFORE UPDATE OF dock_id, start_at, end_at ON tms_appointment
BEGIN SELECT RAISE(ABORT,'book a new appointment instead'); END;
CREATE TRIGGER trg_slot_no_move BEFORE UPDATE OF dock_id, start_at, end_at ON tms_dispatch_slot
BEGIN SELECT RAISE(ABORT,'book a new slot instead'); END;

-- A closed booking cannot be flipped back to BOOKED (would skip the clash check).
CREATE TRIGGER trg_apt_no_revive BEFORE UPDATE OF status ON tms_appointment
WHEN NEW.status='BOOKED' AND OLD.status<>'BOOKED'
BEGIN SELECT RAISE(ABORT,'closed appointment cannot be reopened'); END;
CREATE TRIGGER trg_slot_no_revive BEFORE UPDATE OF status ON tms_dispatch_slot
WHEN NEW.status='BOOKED' AND OLD.status<>'BOOKED'
BEGIN SELECT RAISE(ABORT,'closed slot cannot be reopened'); END;

-- Guard 0 -> >0 qty updates from bypassing one-SKU-per-bin / home-bin rules (R5).
CREATE TRIGGER trg_stock_sku_bin_upd BEFORE UPDATE OF qty ON wms_stock
WHEN NEW.qty>0 AND OLD.qty=0 AND EXISTS (
  SELECT 1 FROM wms_batch nb WHERE nb.batch_id=NEW.batch_id AND (
    EXISTS (SELECT 1 FROM wms_stock s JOIN wms_batch ob ON ob.batch_id=s.batch_id
            WHERE s.bin_id=NEW.bin_id AND s.qty>0 AND ob.sku_id<>nb.sku_id)
    OR EXISTS (SELECT 1 FROM wms_bin w WHERE w.bin_id=NEW.bin_id
               AND w.home_sku_id IS NOT NULL AND w.home_sku_id<>nb.sku_id)
  )
)
BEGIN SELECT RAISE(ABORT,'bin holds a different SKU'); END;

-- Single source of truth for usable vs held stock: also block perishable unknown-expiry and latest QC FAIL (R2).
DROP VIEW IF EXISTS v_stock_detail;
CREATE VIEW v_stock_detail AS
SELECT s.bin_id, s.batch_id, b.sku_id, s.qty, b.received_date, b.expiry_date, z.zone_code, z.zone_type,
  CASE
    WHEN t.stock_class='AVAILABLE' AND b.expiry_date IS NOT NULL
         AND b.expiry_date < (SELECT business_date FROM sys_clock) THEN 'EXPIRED'
    WHEN t.stock_class='AVAILABLE' AND (
         (k.is_perishable=1 AND b.expiry_date IS NULL)
      OR (SELECT json_extract(q.outcome_json, '$.result')
          FROM task_task q
          WHERE q.task_type='QUALITY_INSPECTION' AND q.linked_ref=b.batch_id AND q.status='DONE'
          ORDER BY q.closed_at DESC, q.task_id DESC LIMIT 1) = 'FAIL'
    ) THEN 'HOLD'
    ELSE t.stock_class
  END AS stock_status
FROM wms_stock s
JOIN wms_batch b ON b.batch_id=s.batch_id
JOIN wms_sku k ON k.sku_id=b.sku_id
JOIN wms_bin n ON n.bin_id=s.bin_id
JOIN wms_zone z ON z.zone_code=n.zone_code
JOIN wms_zone_type t ON t.zone_type=z.zone_type
WHERE s.qty>0 AND z.wh_id='WH-01';

-- Durable actual picked commitments per order line, batch and source bin (R1).
CREATE TABLE wms_pick_commitment (
  commitment_id TEXT PRIMARY KEY,               -- PKC-
  order_id TEXT NOT NULL REFERENCES erp_order,
  line_no INTEGER NOT NULL,
  sku_id TEXT NOT NULL REFERENCES wms_sku,
  batch_id TEXT NOT NULL REFERENCES wms_batch,
  source_bin_id TEXT NOT NULL REFERENCES wms_bin,
  qty INTEGER NOT NULL CHECK (qty>0),
  task_id TEXT NOT NULL REFERENCES task_task,
  status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','DISPATCHED')),
  created_at TEXT NOT NULL,
  dispatched_at TEXT,
  FOREIGN KEY (order_id, line_no) REFERENCES erp_order_line(order_id, line_no)
);
CREATE INDEX ix_pick_commit_order ON wms_pick_commitment(order_id, status);
CREATE INDEX ix_pick_commit_bin_batch ON wms_pick_commitment(source_bin_id, batch_id, status);
INSERT OR IGNORE INTO sys_counter(prefix) VALUES ('PKC');

-- Multi-batch adjustment lines under one wms_adjustment_request (R3).
CREATE TABLE wms_adjustment_line (
  adj_id TEXT NOT NULL REFERENCES wms_adjustment_request,
  line_no INTEGER NOT NULL,
  batch_id TEXT NOT NULL REFERENCES wms_batch,
  qty_change INTEGER NOT NULL CHECK (qty_change<>0),
  PRIMARY KEY (adj_id, line_no)
);