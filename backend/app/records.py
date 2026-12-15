"""Retrieve a created record by its reference ID (UJ-01: "the record can be retrieved afterwards")."""
from app.actions.base import many, one

TABLES = {"TSK": ("task_task", "task_id"), "TKT": ("task_ticket", "tkt_id"), "MSG": ("task_outbox", "msg_id"), "PRV": ("sys_preview", "preview_id"),
          "ADJ": ("wms_adjustment_request", "adj_id"), "QDR": ("wms_disposal_request", "qdr_id"), "TRF": ("wms_transfer_request", "trf_id"),
          "COV": ("hr_coverage_request", "cov_id"), "APT": ("tms_appointment", "apt_id"), "DSP": ("tms_dispatch_slot", "dsp_id"),
          "HOV": ("tms_handover", "hov_id"), "DSC": ("wms_discrepancy", "dsc_id"), "RPR": ("erp_reprioritisation", "rpr_id"), "CNT": ("wms_count", "cnt_id"),
          "RTN": ("wms_return", "rtn_id"), "DLV": ("tms_delivery", "delivery_id"), "SO": ("erp_order", "order_id")}


def get_record(conn, ref: str) -> dict:
    ref = (ref or "").strip().upper()
    table = TABLES.get(ref.split("-")[0])
    if not table:
        return {"error": f"I do not recognise reference {ref!r}"}
    rec = one(conn, f"SELECT * FROM {table[0]} WHERE {table[1]}=?", ref)
    if not rec:
        return {"error": f"No record with reference {ref}"}
    if table[0] == "task_task":
        rec["lines"] = many(conn, "SELECT * FROM task_line WHERE task_id=? ORDER BY line_no", ref)
    rec.pop("payload_json", None)
    return {"record": rec}