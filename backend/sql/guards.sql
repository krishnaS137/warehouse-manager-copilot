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