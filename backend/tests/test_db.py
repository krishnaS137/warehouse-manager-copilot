import sqlite3
from datetime import datetime, timezone

import pytest

from app.clock import Clock
from app.config import load_settings
from app.db import apply_clock, audit, maybe_fail, next_id, reset_db, transaction


def fixture_rows(conn):
    conn.executescript("""
    INSERT INTO wms_zone VALUES ('PCK-A','WH-01','Pick A','PICK'),('RSV-A','WH-01','Reserve A','RESERVE');
    INSERT INTO wms_sku(sku_id,name,category,is_perishable) VALUES
      ('SKU-1','Rice','Dry',0),('SKU-2','Oil','Dry',0),('SKU-3','Milk','Dairy',1);
    INSERT INTO wms_bin(bin_id,zone_code,capacity_units,home_sku_id) VALUES
      ('PCK-A-01','PCK-A',100,'SKU-1'),('PCK-A-02','PCK-A',100,'SKU-3'),('RSV-A-01','RSV-A',100,NULL);
    INSERT INTO wms_batch(batch_id,sku_id,received_date,expiry_date) VALUES
      ('LOT-1','SKU-1','2026-12-01',NULL),('LOT-2','SKU-2','2026-12-01',NULL),
      ('LOT-3','SKU-3','2026-11-01','2026-12-11');
    """)


def test_schema_loads_with_views_and_reference_data(conn):
    views = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='view'")}
    assert {"v_stock_detail", "v_sku_stock", "v_zone_fill", "v_ledger_balance"} <= views
    assert conn.execute("SELECT COUNT(*) FROM hr_skill").fetchone()[0] == 9
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_foreign_keys_are_enforced(conn):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO wms_bin(bin_id,zone_code,capacity_units) VALUES ('X','NOPE',10)")


def test_ids_are_sequential_and_roll_back_with_the_transaction(conn):
    with transaction(conn):
        assert next_id(conn, "TSK") == "TSK-000001"
        assert next_id(conn, "TSK") == "TSK-000002"
    with pytest.raises(RuntimeError):
        with transaction(conn):
            next_id(conn, "TSK")
            raise RuntimeError("write failed")
    with transaction(conn):
        assert next_id(conn, "TSK") == "TSK-000003"  # the failed one was not consumed


def test_audit_is_append_only(conn):
    with transaction(conn):
        aud = audit(conn, Clock(), "corr-1", "SYSTEM", "TEST", "X-1", {"k": 1})
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE sys_audit SET event_type='HACK' WHERE audit_id=?", (aud,))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("DELETE FROM sys_audit WHERE audit_id=?", (aud,))


def test_business_date_uses_ist_not_utc(conn):
    late_utc = Clock(datetime(2026, 12, 12, 20, 0, tzinfo=timezone.utc))  # 01:30 IST next day
    apply_clock(conn, late_utc)
    assert conn.execute("SELECT business_date FROM sys_clock").fetchone()[0] == "2026-12-13"


def test_clock_override_text_and_naive_time_rejected():
    assert Clock.from_override("2026-12-12T09:30:00Z").now_iso() == "2026-12-12T09:30:00Z"
    with pytest.raises(ValueError):
        Clock(datetime(2026, 12, 12, 9, 30))


def test_one_sku_per_bin_and_home_bin_rules(conn):
    fixture_rows(conn)
    conn.execute("INSERT INTO wms_stock VALUES ('LOT-1','RSV-A-01',10)")
    with pytest.raises(sqlite3.IntegrityError, match="different SKU"):
        conn.execute("INSERT INTO wms_stock VALUES ('LOT-2','RSV-A-01',5)")
    with pytest.raises(sqlite3.IntegrityError, match="different SKU"):
        conn.execute("INSERT INTO wms_stock VALUES ('LOT-2','PCK-A-01',5)")  # home bin of SKU-1


def test_capacity_enforced_on_insert_and_update_and_key_is_immutable(conn):
    fixture_rows(conn)
    with pytest.raises(sqlite3.IntegrityError, match="capacity"):
        conn.execute("INSERT INTO wms_stock VALUES ('LOT-1','RSV-A-01',101)")
    conn.execute("INSERT INTO wms_stock VALUES ('LOT-1','RSV-A-01',100)")
    with pytest.raises(sqlite3.IntegrityError, match="capacity"):
        conn.execute("UPDATE wms_stock SET qty=101 WHERE batch_id='LOT-1'")
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        conn.execute("UPDATE wms_stock SET bin_id='PCK-A-01' WHERE batch_id='LOT-1'")


def test_expired_status_comes_from_zone_plus_business_date(conn):
    fixture_rows(conn)
    conn.execute("INSERT INTO wms_stock VALUES ('LOT-3','PCK-A-02',20)")  # expired 2026-12-11, today 2026-12-12
    row = conn.execute("SELECT stock_status FROM v_stock_detail WHERE batch_id='LOT-3'").fetchone()
    assert row[0] == "EXPIRED"
    low = conn.execute("SELECT usable, expired, on_hand FROM v_sku_stock WHERE sku_id='SKU-3'").fetchone()
    assert tuple(low) == (0, 20, 20)


def test_dock_rules_clash_direction_and_no_revive(conn):
    conn.executescript("""
    INSERT INTO tms_contact(contact_id,kind,name) VALUES ('SUP-01','SUPPLIER','S');
    INSERT INTO erp_purchase_order VALUES ('PO-1','SUP-01','2026-12-12'),('PO-2','SUP-01','2026-12-12');
    INSERT INTO tms_delivery(delivery_id,po_id,supplier_id,status) VALUES
      ('DLV-1','PO-1','SUP-01','EXPECTED'),('DLV-2','PO-2','SUP-01','EXPECTED');
    INSERT INTO tms_dock VALUES ('DOCK-1','INBOUND',1),('DOCK-3','OUTBOUND',1);
    INSERT INTO tms_appointment VALUES ('APT-1','DLV-1','DOCK-1','2026-12-12T10:00:00Z','2026-12-12T11:00:00Z','BOOKED','x');
    """)
    with pytest.raises(sqlite3.IntegrityError, match="clash"):
        conn.execute("INSERT INTO tms_appointment VALUES ('APT-2','DLV-2','DOCK-1','2026-12-12T10:30:00Z','2026-12-12T11:30:00Z','BOOKED','x')")
    with pytest.raises(sqlite3.IntegrityError, match="inbound dock"):
        conn.execute("INSERT INTO tms_appointment VALUES ('APT-3','DLV-2','DOCK-3','2026-12-12T12:00:00Z','2026-12-12T13:00:00Z','BOOKED','x')")
    with pytest.raises(sqlite3.IntegrityError, match="new appointment"):
        conn.execute("UPDATE tms_appointment SET start_at='2026-12-12T10:30:00Z' WHERE apt_id='APT-1'")
    conn.execute("UPDATE tms_appointment SET status='CANCELLED' WHERE apt_id='APT-1'")
    with pytest.raises(sqlite3.IntegrityError, match="reopened"):
        conn.execute("UPDATE tms_appointment SET status='BOOKED' WHERE apt_id='APT-1'")


def test_zero_to_positive_stock_update_cannot_bypass_sku_bin_rules(conn):
    fixture_rows(conn)
    # LOT-2 sits at qty=0 while RSV-A-01 is empty, then LOT-1 occupies RSV-A-01.
    conn.execute("INSERT INTO wms_stock VALUES ('LOT-2','RSV-A-01',0)")
    conn.execute("INSERT INTO wms_stock VALUES ('LOT-1','RSV-A-01',10)")
    with pytest.raises(sqlite3.IntegrityError, match="different SKU"):
        conn.execute("UPDATE wms_stock SET qty=5 WHERE batch_id='LOT-2' AND bin_id='RSV-A-01'")


def test_qc_fail_and_perishable_unknown_expiry_are_held_not_usable(conn):
    fixture_rows(conn)
    conn.execute("INSERT INTO wms_batch(batch_id,sku_id,received_date,expiry_date) VALUES ('LOT-4','SKU-3','2026-12-01',NULL)")
    conn.execute("INSERT INTO wms_stock VALUES ('LOT-4','PCK-A-02',15)")
    row = conn.execute("SELECT stock_status FROM v_stock_detail WHERE batch_id='LOT-4'").fetchone()
    assert row[0] == "HOLD"
    sku3 = conn.execute("SELECT on_hand, usable, on_hold FROM v_sku_stock WHERE sku_id='SKU-3'").fetchone()
    assert tuple(sku3) == (15, 0, 15)

    conn.executescript("""
    INSERT INTO hr_staff VALUES ('EMP-01','Test Inspector','MORNING',1,1);
    INSERT INTO wms_stock VALUES ('LOT-1','PCK-A-01',10);
    INSERT INTO task_task(task_id,task_type,title,owner_id,due_at,status,work_units,linked_ref,target_key,outcome_json,created_by,created_at,closed_at)
    VALUES ('TSK-000001','QUALITY_INSPECTION','QC LOT-1','EMP-01','2026-12-12T08:00:00Z','DONE',1,'LOT-1','LOT-1','{"result":"FAIL"}','MANAGER','2026-12-12T07:00:00Z','2026-12-12T08:00:00Z');
    """)
    assert conn.execute("SELECT stock_status FROM v_stock_detail WHERE batch_id='LOT-1'").fetchone()[0] == "HOLD"
    assert conn.execute("SELECT usable, on_hold FROM v_sku_stock WHERE sku_id='SKU-1'").fetchone()[:] == (0, 10)


def test_pick_commitment_and_adjustment_line_tables(conn):
    fixture_rows(conn)
    conn.executescript("""
    INSERT INTO hr_staff VALUES ('EMP-01','Picker','MORNING',1,1);
    INSERT INTO erp_customer VALUES ('CUS-01','Mart');
    INSERT INTO erp_order(order_id,customer_id,created_at,status) VALUES ('SO-1','CUS-01','2026-12-12T06:00:00Z','PICKING');
    INSERT INTO erp_order_line VALUES ('SO-1',1,'SKU-1',10);
    INSERT INTO task_task(task_id,task_type,title,owner_id,due_at,status,work_units,linked_ref,target_key,created_by,created_at)
    VALUES ('TSK-000001','PICK','Pick SO-1','EMP-01','2026-12-12T10:00:00Z','DONE',10,'SO-1','SO-1','MANAGER','2026-12-12T06:30:00Z');
    INSERT INTO wms_count VALUES ('CNT-000001','PCK-A-01','SKU-1',10,8,'COMPLETED',NULL,NULL,'2026-12-12T06:00:00Z','2026-12-12T07:00:00Z');
    INSERT INTO wms_adjustment_request VALUES ('ADJ-000001','CNT-000001','PCK-A-01','SKU-1','LOT-1',-2,'recount','PENDING','2026-12-12T07:30:00Z',NULL);
    INSERT INTO wms_adjustment_line VALUES ('ADJ-000001',1,'LOT-1',-2);
    """)
    with transaction(conn):
        pkc_id = next_id(conn, "PKC")
        conn.execute(
            "INSERT INTO wms_pick_commitment VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (pkc_id, "SO-1", 1, "SKU-1", "LOT-1", "PCK-A-01", 6, "TSK-000001", "ACTIVE", "2026-12-12T07:00:00Z", None),
        )
    assert pkc_id == "PKC-000001"
    assert conn.execute("SELECT COUNT(*) FROM wms_adjustment_line WHERE adj_id='ADJ-000001'").fetchone()[0] == 1


def test_maybe_fail_rolls_back_transaction(conn, monkeypatch):
    monkeypatch.setenv("FAIL_WRITE_AT", "ACT-24:task")
    with pytest.raises(RuntimeError, match="injected write failure"):
        with transaction(conn):
            next_id(conn, "TSK")
            maybe_fail("ACT-24:task")
    with transaction(conn):
        assert next_id(conn, "TSK") == "TSK-000001"


def test_reset_db_and_config_defaults(tmp_path):
    db_file = tmp_path / "fresh.db"
    c = reset_db(db_file)
    try:
        assert c.execute("SELECT COUNT(*) FROM hr_skill").fetchone()[0] == 9
        assert c.execute("SELECT next_no FROM sys_counter WHERE prefix='PKC'").fetchone()[0] == 1
    finally:
        c.close()
    settings = load_settings()
    assert settings.gemini_model
    assert settings.gemini_fallback_model
    assert settings.groq_model