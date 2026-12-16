const IST_DATETIME_FMT = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "numeric",
  minute: "2-digit",
  hour12: true,
});

const IST_SHORT_FMT = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  day: "numeric",
  month: "short",
  hour: "numeric",
  minute: "2-digit",
  hour12: true,
});

const IST_DATE_FMT = new Intl.DateTimeFormat("en-IN", {
  timeZone: "Asia/Kolkata",
  day: "numeric",
  month: "short",
  year: "numeric",
});

export const ACTION_TITLES = {
  "ACT-11": "Schedule Dock Appointment",
  "ACT-12": "Unload & Receive Delivery",
  "ACT-13": "Log Delivery Discrepancy",
  "ACT-14": "Assign Quality Inspection",
  "ACT-15": "Assign Putaway",
  "ACT-16": "Replenish Pick Bin",
  "ACT-17": "Assign Cycle Count",
  "ACT-18": "Stock Adjustment",
  "ACT-19": "Quarantine or Disposal",
  "ACT-20": "Stock Transfer",
  "ACT-21": "Assign Order Picking",
  "ACT-22": "Reprioritise Order",
  "ACT-23": "Assign Order Packing",
  "ACT-24": "Book Dispatch & Loading",
  "ACT-25": "Shipment Handover",
  "ACT-26": "Inspect Customer Return",
  "ACT-27": "Shift Coverage / Reassign",
  "ACT-28": "Raise Safety or Maint Ticket",
  "ACT-29": "Update or Close Task/Ticket",
  "ACT-30": "Send Daily Summary",
  "EXT-01": "Message Supplier or Carrier",
  BATCH: "Combined Action Plan",
};

const OUTBOX_KIND_LABELS = {
  DAILY_SUMMARY: "Daily Summary",
  ASSIGNEE_NOTICE: "Staff Notice",
  EXTERNAL: "Supplier / Carrier Notice",
  ESCALATION: "Escalation Alert",
};

const INSIGHT_NAMES = {
  "INS-01": "Inbound Deliveries",
  "INS-02": "Yesterday vs Plan",
  "INS-03": "At-Risk Orders",
  "INS-04": "Low Stock & Pick Bins",
  "INS-05": "Zone Capacity",
  "INS-06": "Ageing & Expiry",
  "INS-07": "Count Discrepancies",
  "INS-08": "Picking Efficiency",
  "INS-09": "Shift Staffing",
  "INS-10": "Operational Priorities",
};

const TOOL_LABELS = {
  tool_inbound_status: "Checked inbound deliveries",
  tool_daily_plan_comparison: "Checked plan vs actual",
  tool_order_risk: "Checked at-risk orders",
  tool_stock_and_bins: "Checked low stock & pick bins",
  tool_zone_capacity: "Checked zone capacity",
  tool_stock_age_expiry: "Checked ageing & expiry stock",
  tool_count_discrepancies: "Checked cycle count discrepancies",
  tool_picking_performance: "Checked picking performance",
  tool_staffing_workload: "Checked shift staffing",
  tool_operational_priorities: "Checked top operational priorities",
  tool_lookup_records: "Looked up warehouse records",
  tool_get_conversation_lists: "Checked recent list memory",
  tool_resolve_staff: "Looked up staff availability",
  prepare_warehouse_task: "Prepared action proposal",
  prepare_batch_actions: "Prepared combined action proposal",
  "prepare:BATCH": "Prepared combined action proposal",
};

const ENUM_LABELS = {
  NOT_ARRIVED: "Not arrived",
  ARRIVED_WAITING: "Arrived & waiting",
  PAST_CUTOFF: "Past cutoff",
  NO_DISPATCH_SLOT: "No dispatch slot",
  SHORT_STOCK: "Short stock",
  NOT_PACKED: "Not yet packed",
  LATE_CUTOFF_SHIFT: "After shift hours",
  NEAR_EXPIRY: "Near expiry",
  AGEING: "Ageing (>60d)",
  SLOW_MOVING: "Slow moving",
  EXPIRED: "Expired",
  ON_SHIFT: "On shift",
  NOT_SCHEDULED: "Not scheduled",
  LEAVE: "On leave",
  QUALITY_INSPECTION: "Quality inspection",
  CYCLE_COUNT: "Cycle count",
  UNLOADING: "Unloading",
  PUTAWAY: "Putaway",
  REPLENISH: "Replenishment",
  PICKING: "Picking",
  PACKING: "Packing",
  LOADING: "Loading",
  RETURN_INSPECTION: "Return inspection",
  DAILY_SUMMARY: "Daily summary",
  LATE_DELIVERY_FOLLOWUP: "Late delivery follow-up",
  DELIVERY_ETA_CHECK: "Delivery ETA check",
  DISPATCH_COORDINATION: "Dispatch coordination",
};

export function isIsoTimestamp(val) {
  return typeof val === "string" && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/.test(val);
}

export function formatIstDateTime(val, { short = false } = {}) {
  if (!val) return "—";
  if (typeof val === "string" && /^\d{4}-\d{2}-\d{2}$/.test(val.trim())) {
    const dt = new Date(`${val.trim()}T00:00:00+05:30`);
    return Number.isNaN(dt.getTime()) ? val : IST_DATE_FMT.format(dt);
  }
  const dt = new Date(val);
  if (Number.isNaN(dt.getTime())) return String(val);
  return (short ? IST_SHORT_FMT : IST_DATETIME_FMT).format(dt);
}

export function humanizeEnum(val) {
  if (val === null || val === undefined || val === "") return "—";
  const s = String(val).trim();
  if (ENUM_LABELS[s]) return ENUM_LABELS[s];
  if (/^[A-Z0-9_]+$/.test(s)) {
    return s
      .toLowerCase()
      .split("_")
      .map((w) => (w ? w[0].toUpperCase() + w.slice(1) : ""))
      .join(" ");
  }
  return s;
}

export function formatDurationHours(hours) {
  if (hours === null || hours === undefined || Number.isNaN(Number(hours))) return "—";
  const n = Number(hours);
  const abs = Math.abs(n);
  if (abs < 1) {
    const mins = Math.round(abs * 60);
    return `${mins} min`;
  }
  return `${abs.toFixed(1)} hrs`;
}

/**
 * Replaces raw Python repr dicts/lists and ISO UTC timestamps inside text (e.g. legacy DB previews/outbox).
 */
export function cleanLegacyEmbeddedData(text) {
  if (!text || typeof text !== "string") return "";
  let out = text;

  // Replace embedded Plan vs Actual Python list repr
  out = out.replace(/Plan vs Actual:\s*(\[\{[\s\S]*?\}\])/gi, (_, listStr) => {
    try {
      const jsonish = listStr
        .replace(/'/g, '"')
        .replace(/\bNone\b/g, "null")
        .replace(/\bTrue\b/g, "true")
        .replace(/\bFalse\b/g, "false");
      const arr = JSON.parse(jsonish);
      if (Array.isArray(arr)) {
        const parts = arr.map((r) => {
          const kind = humanizeEnum(r.kind || "Activity");
          if (r.plan === null || r.plan === undefined) {
            return `${kind}: ${r.actual ?? 0} units actual (no plan set)`;
          }
          const pct = r.variance_pct !== null && r.variance_pct !== undefined
            ? ` (${r.variance_pct > 0 ? "+" : ""}${r.variance_pct}%)`
            : "";
          return `${kind}: ${r.actual ?? 0} of ${r.plan} planned units${pct}`;
        });
        return `Plan vs Actual: ${parts.join("; ")}`;
      }
    } catch {
      // fall through
    }
    return `Plan vs Actual: ${listStr}`;
  });

  // Replace embedded Picking Performance team={...} repr
  out = out.replace(/Picking Performance:\s*team=(\{[\s\S]*?\})/gi, (_, objStr) => {
    try {
      const jsonish = objStr
        .replace(/'/g, '"')
        .replace(/\bNone\b/g, "null")
        .replace(/\bTrue\b/g, "true")
        .replace(/\bFalse\b/g, "false");
      const tm = JSON.parse(jsonish);
      const rate = tm.units_per_hour != null ? `${tm.units_per_hour} u/hr` : "n/a";
      const acc = tm.accuracy_pct != null ? `${tm.accuracy_pct}%` : "n/a";
      return `Picking Performance: ${tm.units ?? 0} units in ${tm.hours_logged ?? 0} hrs (rate ${rate}, accuracy ${acc})`;
    } catch {
      // fall through
    }
    return `Picking Performance: ${objStr}`;
  });

  // Replace inline ISO timestamps with readable IST time
  out = out.replace(/\b\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})\b/g, (iso) =>
    formatIstDateTime(iso, { short: true })
  );

  return out;
}

/**
 * Splits combined or multi-line approval summary into a clean headline + numbered steps.
 */
export function parsePreviewSummary(summaryText) {
  const cleaned = cleanLegacyEmbeddedData(summaryText || "");
  if (!cleaned) return { headline: "", steps: [] };

  // Handle inline numbered steps like "Combined approval for 4 action(s): 1. ... 2. ... 3. ..."
  const combinedMatch = cleaned.match(/^(Combined approval for \d+ action\(s\):)\s*([\s\S]+)$/i);
  if (combinedMatch) {
    const headline = combinedMatch[1];
    const body = combinedMatch[2].trim();
    const stepMatches = body
      .split(/(?:^|\n|\s+)(?=\d+\.\s+[A-Z])/g)
      .map((s) => s.trim().replace(/^\d+\.\s*/, "").trim())
      .filter(Boolean);
    if (stepMatches.length > 0) {
      return { headline, steps: stepMatches };
    }
  }

  const lines = cleaned.split("\n").map((l) => l.trim()).filter(Boolean);
  if (lines.length > 1) {
    const steps = lines.slice(1).map((l) => l.replace(/^[-*]\s*/, "").replace(/^\d+\.\s*/, ""));
    return { headline: lines[0], steps };
  }
  return { headline: cleaned, steps: [] };
}

/**
 * Formats preview display_fields cleanly for operators, hiding noisy technical flags and formatting timestamps.
 */
export function humanizePreviewFields(preview) {
  if (!preview) return [];
  const raw = preview.display_fields?.length
    ? preview.display_fields
    : Object.entries(preview.payload || {}).map(([k, v]) => ({
        label: humanizeEnum(k),
        value: typeof v === "object" ? JSON.stringify(v) : String(v),
      }));

  const skipLabels = new Set(["Strict Batch", "Resend", "Reschedule Apt Id"]);
  const hasBatchSteps = preview.action_code === "BATCH" && parsePreviewSummary(preview.summary).steps.length > 0;

  return raw
    .filter((f) => {
      if (!f || f.value === "" || f.value === "None" || f.value === "null") return false;
      if (skipLabels.has(f.label)) return false;
      if (hasBatchSteps && f.label === "Included Actions") return false;
      return true;
    })
    .map((f) => {
      let val = f.value;
      if (isIsoTimestamp(val)) {
        val = formatIstDateTime(val);
      } else if (/^\d{4}-\d{2}-\d{2}$/.test(String(val).trim())) {
        val = formatIstDateTime(val);
      } else if (val === "True" || val === "true") {
        val = "Yes";
      } else if (val === "False" || val === "false") {
        val = "No";
      } else if (typeof val === "string") {
        val = cleanLegacyEmbeddedData(val);
        if (/^[A-Z0-9_]+$/.test(val) && !/^[A-Z]{2,4}-\d+/.test(val)) {
          val = humanizeEnum(val);
        }
      }
      return { label: f.label, value: val };
    });
}

export function getOutboxKindLabel(kind) {
  return OUTBOX_KIND_LABELS[kind] || humanizeEnum(kind);
}

export function humanizeOutboxMessage(msg) {
  const recipient = msg.recipient_name || msg.recipient_id || "Unknown recipient";
  const roleHint = msg.recipient_role && !recipient.includes(msg.recipient_role) ? msg.recipient_role : "";
  let subject = cleanLegacyEmbeddedData(msg.subject || "");
  subject = subject.replace(/\b([A-Z]+_[A-Z_]+)\b/g, (m) => humanizeEnum(m));
  let body = cleanLegacyEmbeddedData(msg.body || "");
  body = body.replace(/\b([A-Z]+_[A-Z_]+)\b/g, (m) => (ENUM_LABELS[m] ? ENUM_LABELS[m] : m));

  return {
    ...msg,
    kindLabel: getOutboxKindLabel(msg.msg_kind),
    recipientDisplay: roleHint ? `${recipient} (${roleHint})` : recipient,
    subjectDisplay: subject,
    bodyDisplay: body,
    timeDisplay: formatIstDateTime(msg.created_at),
  };
}

function makeSearchBlob(obj) {
  try {
    return JSON.stringify(obj).toLowerCase();
  } catch {
    return "";
  }
}

function formatLinesSummary(lines) {
  if (!Array.isArray(lines) || lines.length === 0) return "—";
  return lines
    .map((ln) => {
      const name = ln.sku_name || ln.sku_id || "Item";
      if (ln.ordered_qty !== undefined) {
        const shortTxt = ln.shortfall > 0 ? ` (${ln.shortfall} short)` : "";
        return `${name} × ${ln.ordered_qty}${shortTxt}`;
      }
      if (ln.expected_qty !== undefined) {
        return `${name}: ${ln.received_qty ?? 0}/${ln.expected_qty} rec'd`;
      }
      return `${name}`;
    })
    .join(", ");
}

function cleanPriorityTitle(title) {
  if (!title) return "Operational issue";
  return String(title)
    .replace(/\b(?:DLV|SO|TSK|TKT|SKU|CNT|ADJ)-\d+\b\s*/g, "")
    .replace(/\(\s*\)/g, "")
    .replace(/\s{2,}/g, " ")
    .trim();
}

function humanizeActionCodes(codesText) {
  if (!codesText) return "—";
  return String(codesText)
    .split(/\s*\/\s*|\s*,\s*/)
    .map((c) => ACTION_TITLES[c.trim()] || c.trim())
    .join(" or ");
}

/**
 * Builds human-readable column definitions and transformed rows for Live Insights (INS-01..INS-10).
 */
export function buildInsightTable(code, items = []) {
  if (!Array.isArray(items) || items.length === 0) {
    return { columns: [], rows: [] };
  }

  switch (code) {
    case "INS-01":
      return {
        columns: [
          { key: "supplier", label: "Supplier" },
          { key: "po", label: "PO Ref", mono: true },
          { key: "expected", label: "Expected Time" },
          { key: "status", label: "Status", isStatus: true },
          { key: "delay", label: "Delay", numeric: true },
          { key: "stage", label: "Arrival State" },
          { key: "dock", label: "Dock" },
          { key: "items", label: "Contents" },
          { key: "unloading", label: "Unloading Task" },
        ],
        rows: items.map((r, i) => ({
          _rowKey: r.delivery_id || i,
          _searchText: makeSearchBlob(r),
          supplier: r.supplier_name || r.supplier_id,
          po: r.po_id || "—",
          expected: r.expected_at ? formatIstDateTime(r.expected_at, { short: true }) : "Unscheduled",
          status: r.status,
          delay: r.overdue ? `${formatDurationHours(r.hours_late)} late` : "On time",
          stage: r.overdue_class ? humanizeEnum(r.overdue_class) : "—",
          dock: r.dock_id ? r.dock_id.replace("DOCK-", "Dock ") : "Unscheduled",
          items: formatLinesSummary(r.lines),
          unloading: r.open_unloading_task_id ? `Assigned (${r.open_unloading_task_id})` : "Not assigned",
        })),
      };

    case "INS-02":
      return {
        columns: [
          { key: "activity", label: "Activity" },
          { key: "plan", label: "Planned Units", numeric: true },
          { key: "actual", label: "Actual Units", numeric: true },
          { key: "variance", label: "Variance", numeric: true },
          { key: "variancePct", label: "Variance %", numeric: true },
        ],
        rows: items.map((r, i) => ({
          _rowKey: r.kind || i,
          _searchText: makeSearchBlob(r),
          activity: humanizeEnum(r.kind),
          plan: r.plan !== null && r.plan !== undefined ? `${r.plan} units` : "No plan set",
          actual: `${r.actual ?? 0} units`,
          variance: r.variance !== null && r.variance !== undefined ? `${r.variance > 0 ? "+" : ""}${r.variance}` : "—",
          variancePct: r.variance_pct !== null && r.variance_pct !== undefined ? `${r.variance_pct > 0 ? "+" : ""}${r.variance_pct}%` : "—",
        })),
      };

    case "INS-03":
      return {
        columns: [
          { key: "customer", label: "Customer" },
          { key: "priority", label: "Priority", isStatus: true },
          { key: "status", label: "Stage", isStatus: true },
          { key: "cutoff", label: "Dispatch Cutoff" },
          { key: "timeLeft", label: "Window" },
          { key: "reasons", label: "Risk Factors" },
          { key: "items", label: "Order Contents" },
          { key: "pickState", label: "Picking" },
        ],
        rows: items.map((r, i) => ({
          _rowKey: r.order_id || i,
          _searchText: makeSearchBlob(r),
          customer: r.customer_name || r.customer_id,
          priority: r.priority,
          status: r.status,
          cutoff: r.cutoff_at ? formatIstDateTime(r.cutoff_at, { short: true }) : "Unset",
          timeLeft:
            r.hours_left === null || r.hours_left === undefined
              ? "—"
              : r.hours_left < 0
                ? `${formatDurationHours(r.hours_left)} overdue`
                : `${formatDurationHours(r.hours_left)} left`,
          reasons: Array.isArray(r.risk_reasons) && r.risk_reasons.length > 0
            ? r.risk_reasons.map(humanizeEnum).join(", ")
            : "Unassessed",
          items: formatLinesSummary(r.lines),
          pickState: r.open_pick_task_id ? `In progress (${r.open_pick_task_id})` : r.slot_id ? "Dock booked" : "Unassigned",
        })),
      };

    case "INS-04":
      return {
        columns: [
          { key: "product", label: "Product" },
          { key: "available", label: "Available", numeric: true },
          { key: "minLevel", label: "Min Level", numeric: true },
          { key: "shortfall", label: "Shortfall", numeric: true },
          { key: "pickBin", label: "Pick Bin Level" },
          { key: "reserve", label: "Reserve Stock", numeric: true },
          { key: "backup", label: "Backup (WH-02)", numeric: true },
          { key: "issues", label: "Stock Notes" },
        ],
        rows: items.map((r, i) => {
          const pb = r.pick_bin;
          const pickTxt = pb
            ? `${pb.bin_id}: ${pb.usable_qty ?? 0} / ${pb.min_units ?? 0} min`
            : "No pick bin";
          const notes = [];
          if (r.quarantined > 0) notes.push(`${r.quarantined} quarantined`);
          if (r.expired > 0) notes.push(`${r.expired} expired`);
          if (r.damaged > 0) notes.push(`${r.damaged} damaged`);
          if (r.on_hold > 0) notes.push(`${r.on_hold} on hold`);
          if (pb?.open_replenishment_task_id) notes.push(`Replenishment open`);
          return {
            _rowKey: r.sku_id || i,
            _searchText: makeSearchBlob(r),
            product: r.name || r.sku_id,
            available: `${r.available ?? 0} units`,
            minLevel: `${r.min_level ?? 0} units`,
            shortfall: r.shortfall > 0 ? `${r.shortfall} short` : "0",
            pickBin: pickTxt,
            reserve: `${pb?.usable_reserve_qty ?? 0} usable`,
            backup: `${r.wh2_qty ?? 0} units`,
            issues: notes.length > 0 ? notes.join(", ") : "Healthy",
          };
        }),
      };

    case "INS-05":
      return {
        columns: [
          { key: "zone", label: "Zone" },
          { key: "type", label: "Zone Type" },
          { key: "fillPct", label: "Fill %", numeric: true },
          { key: "units", label: "Stored Units", numeric: true },
          { key: "bins", label: "Bins Used", numeric: true },
          { key: "free", label: "Free Capacity", numeric: true },
          { key: "status", label: "Status", isStatus: true },
        ],
        rows: items.map((r, i) => ({
          _rowKey: r.zone_code || i,
          _searchText: makeSearchBlob(r),
          zone: r.zone_code,
          type: humanizeEnum(r.zone_type),
          fillPct: `${Number(r.fill_pct ?? 0).toFixed(1)}%`,
          units: `${r.units ?? 0} / ${r.capacity_units ?? 0}`,
          bins: `${r.bins_occupied ?? 0} / ${r.bins_total ?? 0}`,
          free: `${r.free_units ?? 0} units`,
          status: r.near_full ? "WARNING" : "OK",
        })),
      };

    case "INS-06":
      return {
        columns: [
          { key: "product", label: "Product" },
          { key: "location", label: "Bin / Zone", mono: true },
          { key: "qty", label: "Quantity", numeric: true },
          { key: "age", label: "Age", numeric: true },
          { key: "expiry", label: "Expiry Date" },
          { key: "daysLeft", label: "Shelf Life" },
          { key: "alerts", label: "Flags" },
          { key: "status", label: "Stock Status", isStatus: true },
        ],
        rows: items.map((r, i) => ({
          _rowKey: `${r.batch_id}-${r.bin_id}-${i}`,
          _searchText: makeSearchBlob(r),
          product: r.sku_name || r.sku_id,
          location: `${r.bin_id} (${r.zone_code})`,
          qty: `${r.qty ?? 0} units`,
          age: r.age_days !== null && r.age_days !== undefined ? `${r.age_days} days` : "Unknown",
          expiry: r.expiry_date ? formatIstDateTime(r.expiry_date) : "Missing date",
          daysLeft:
            r.days_left === null || r.days_left === undefined
              ? "—"
              : r.days_left < 0
                ? `${Math.abs(r.days_left)}d overdue`
                : `${r.days_left}d left`,
          alerts: Array.isArray(r.flags) && r.flags.length > 0 ? r.flags.map(humanizeEnum).join(", ") : "—",
          status: r.stock_status,
        })),
      };

    case "INS-07":
      return {
        columns: [
          { key: "product", label: "Product" },
          { key: "bin", label: "Bin", mono: true },
          { key: "counter", label: "Counted By" },
          { key: "completed", label: "Counted On" },
          { key: "expected", label: "System Qty", numeric: true },
          { key: "counted", label: "Counted Qty", numeric: true },
          { key: "variance", label: "Variance", numeric: true },
          { key: "nextStep", label: "Recommended Next Step" },
        ],
        rows: items.map((r, i) => ({
          _rowKey: r.cnt_id || i,
          _searchText: makeSearchBlob(r),
          product: r.sku_name || r.sku_id,
          bin: r.bin_id,
          counter: r.counter_name || r.counted_by || "—",
          completed: formatIstDateTime(r.completed_at, { short: true }),
          expected: `${r.expected_qty ?? 0}`,
          counted: `${r.counted_qty ?? 0}`,
          variance: `${r.variance > 0 ? "+" : ""}${r.variance} (${r.variance_pct > 0 ? "+" : ""}${r.variance_pct}%)`,
          nextStep: r.open_adjustment_id
            ? `Adjustment pending`
            : r.needs_recount
              ? "Recount bin first"
              : "Raise stock adjustment",
        })),
      };

    case "INS-08":
      return {
        columns: [
          { key: "picker", label: "Staff Member" },
          { key: "units", label: "Units Picked", numeric: true },
          { key: "hours", label: "Hours Logged", numeric: true },
          { key: "rate", label: "Pick Rate", numeric: true },
          { key: "accuracy", label: "Line Accuracy", numeric: true },
        ],
        rows: items.map((r, i) => ({
          _rowKey: r.staff_id || i,
          _searchText: makeSearchBlob(r),
          picker: r.full_name || r.staff_id,
          units: `${r.units ?? 0} units`,
          hours: `${Number(r.hours_logged ?? 0).toFixed(1)} hrs`,
          rate: r.units_per_hour !== null && r.units_per_hour !== undefined ? `${r.units_per_hour} u/hr` : "Cannot calculate",
          accuracy: r.accuracy_pct !== null && r.accuracy_pct !== undefined ? `${r.accuracy_pct}%` : "Cannot calculate",
        })),
      };

    case "INS-09":
      return {
        columns: [
          { key: "shift", label: "Shift" },
          { key: "skill", label: "Skill Group" },
          { key: "headcount", label: "On-Shift / Min", numeric: true },
          { key: "workload", label: "Workload / Capacity", numeric: true },
          { key: "util", label: "Utilisation", numeric: true },
          { key: "status", label: "Status", isStatus: true },
        ],
        rows: items.map((r, i) => ({
          _rowKey: `${r.shift_code}-${r.skill}-${i}`,
          _searchText: makeSearchBlob(r),
          shift: humanizeEnum(r.shift_code),
          skill: humanizeEnum(r.skill),
          headcount: `${r.available_headcount ?? 0} / ${r.min_headcount ?? 0} min`,
          workload: `${Number(r.workload_hours ?? 0).toFixed(1)} / ${Number(r.capacity_hours ?? 0).toFixed(1)} hrs`,
          util: `${Number(r.utilisation_pct ?? 0).toFixed(1)}%`,
          status: r.status,
        })),
      };

    case "INS-10":
      return {
        columns: [
          { key: "rank", label: "Rank", numeric: true },
          { key: "issue", label: "Operational Issue" },
          { key: "details", label: "Details" },
          { key: "category", label: "Area" },
          { key: "deadline", label: "Deadline" },
          { key: "suggested", label: "Suggested Action" },
        ],
        rows: items.map((r, i) => ({
          _rowKey: `${r.target_id}-${i}`,
          _searchText: makeSearchBlob(r),
          rank: `#${r.priority_rank ?? i + 1}`,
          issue: cleanPriorityTitle(r.title),
          details: String(r.reason || "—").replace(/\b(NOT_ARRIVED|ARRIVED_WAITING|PAST_CUTOFF|NO_DISPATCH_SLOT)\b/g, (m) =>
            humanizeEnum(m)
          ),
          category: INSIGHT_NAMES[r.source_insight] || r.source_insight,
          deadline: r.display_deadline ? formatIstDateTime(r.display_deadline, { short: true }) : "—",
          suggested: humanizeActionCodes(r.recommended_action),
        })),
      };

    default:
      return { columns: [], rows: items };
  }
}

/**
 * Builds human-readable columns & rows for all 16 Warehouse Records tabs.
 */
export function buildRecordsTable(kind, records = []) {
  if (!Array.isArray(records) || records.length === 0) {
    return { columns: [], rows: [] };
  }

  switch (kind) {
    case "task":
      return {
        columns: [
          { key: "title", label: "Task" },
          { key: "type", label: "Type" },
          { key: "owner", label: "Assigned To" },
          { key: "priority", label: "Priority", isStatus: true },
          { key: "status", label: "Status", isStatus: true },
          { key: "due", label: "Due" },
          { key: "units", label: "Work Units", numeric: true },
          { key: "ref", label: "Task Ref", mono: true },
        ],
        rows: records.map((r) => ({
          _rowKey: r.task_id,
          _searchText: makeSearchBlob(r),
          title: r.title,
          type: humanizeEnum(r.task_type),
          owner: r.owner_name || r.owner_id || "Unassigned",
          priority: r.priority,
          status: r.status,
          due: r.due_at ? formatIstDateTime(r.due_at, { short: true }) : "—",
          units: r.work_units ?? "—",
          ref: r.task_id,
        })),
      };

    case "ticket":
      return {
        columns: [
          { key: "description", label: "Issue Description" },
          { key: "type", label: "Category" },
          { key: "target", label: "Location / Target" },
          { key: "owner", label: "Owner" },
          { key: "severity", label: "Severity", isStatus: true },
          { key: "status", label: "Status", isStatus: true },
          { key: "created", label: "Logged" },
          { key: "ref", label: "Ticket Ref", mono: true },
        ],
        rows: records.map((r) => ({
          _rowKey: r.tkt_id,
          _searchText: makeSearchBlob(r),
          description: r.description,
          type: humanizeEnum(r.ticket_type),
          target: `${humanizeEnum(r.target_kind)}: ${r.target_id}`,
          owner: r.owner_name || r.owner_id || "Unassigned",
          severity: r.severity,
          status: r.status,
          created: formatIstDateTime(r.created_at, { short: true }),
          ref: r.tkt_id,
        })),
      };

    case "order":
      return {
        columns: [
          { key: "customer", label: "Customer" },
          { key: "priority", label: "Priority", isStatus: true },
          { key: "status", label: "Stage", isStatus: true },
          { key: "cutoff", label: "Dispatch Cutoff" },
          { key: "dispatched", label: "Dispatched" },
          { key: "ref", label: "Order Ref", mono: true },
        ],
        rows: records.map((r) => ({
          _rowKey: r.order_id,
          _searchText: makeSearchBlob(r),
          customer: r.customer_name || r.customer_id,
          priority: r.priority,
          status: r.status,
          cutoff: r.cutoff_at ? formatIstDateTime(r.cutoff_at, { short: true }) : "Unset",
          dispatched: r.dispatched_at ? formatIstDateTime(r.dispatched_at, { short: true }) : "—",
          ref: r.order_id,
        })),
      };

    case "delivery":
      return {
        columns: [
          { key: "supplier", label: "Supplier" },
          { key: "po", label: "PO Ref", mono: true },
          { key: "status", label: "Status", isStatus: true },
          { key: "expected", label: "Expected" },
          { key: "arrived", label: "Arrived" },
          { key: "received", label: "Received" },
          { key: "ref", label: "Delivery Ref", mono: true },
        ],
        rows: records.map((r) => ({
          _rowKey: r.delivery_id,
          _searchText: makeSearchBlob(r),
          supplier: r.supplier_name || r.supplier_id,
          po: r.po_id,
          status: r.status,
          expected: r.expected_at ? formatIstDateTime(r.expected_at, { short: true }) : "Unscheduled",
          arrived: r.arrived_at ? formatIstDateTime(r.arrived_at, { short: true }) : "—",
          received: r.received_at ? formatIstDateTime(r.received_at, { short: true }) : "—",
          ref: r.delivery_id,
        })),
      };

    case "appointment":
      return {
        columns: [
          { key: "supplier", label: "Supplier" },
          { key: "dock", label: "Dock" },
          { key: "window", label: "Scheduled Window" },
          { key: "status", label: "Status", isStatus: true },
          { key: "po", label: "PO Ref", mono: true },
        ],
        rows: records.map((r) => ({
          _rowKey: r.apt_id,
          _searchText: makeSearchBlob(r),
          supplier: r.supplier_name || r.delivery_id,
          dock: r.dock_id ? r.dock_id.replace("DOCK-", "Dock ") : "—",
          window: `${formatIstDateTime(r.start_at, { short: true })} → ${formatIstDateTime(r.end_at, { short: true })}`,
          status: r.status,
          po: r.po_id || r.delivery_id,
        })),
      };

    case "dispatch_slot":
      return {
        columns: [
          { key: "customer", label: "Customer" },
          { key: "carrier", label: "Carrier" },
          { key: "dock", label: "Dock" },
          { key: "window", label: "Loading Window" },
          { key: "status", label: "Status", isStatus: true },
          { key: "orderRef", label: "Order Ref", mono: true },
        ],
        rows: records.map((r) => ({
          _rowKey: r.dsp_id,
          _searchText: makeSearchBlob(r),
          customer: r.customer_name || r.order_id,
          carrier: r.carrier_name || r.carrier_id,
          dock: r.dock_id ? r.dock_id.replace("DOCK-", "Dock ") : "—",
          window: `${formatIstDateTime(r.start_at, { short: true })} → ${formatIstDateTime(r.end_at, { short: true })}`,
          status: r.status,
          orderRef: r.order_id,
        })),
      };

    case "handover":
      return {
        columns: [
          { key: "customer", label: "Customer" },
          { key: "carrier", label: "Carrier" },
          { key: "reference", label: "Handover Ref", mono: true },
          { key: "handedAt", label: "Handed Over" },
          { key: "orderRef", label: "Order Ref", mono: true },
        ],
        rows: records.map((r) => ({
          _rowKey: r.hov_id,
          _searchText: makeSearchBlob(r),
          customer: r.customer_name || r.order_id,
          carrier: r.carrier_name || r.carrier_id,
          reference: r.reference_no,
          handedAt: formatIstDateTime(r.handed_over_at, { short: true }),
          orderRef: r.order_id,
        })),
      };

    case "adjustment":
      return {
        columns: [
          { key: "product", label: "Product" },
          { key: "bin", label: "Bin / Zone" },
          { key: "change", label: "Qty Change", numeric: true },
          { key: "reason", label: "Reason" },
          { key: "status", label: "Status", isStatus: true },
          { key: "created", label: "Requested" },
          { key: "ref", label: "Ref", mono: true },
        ],
        rows: records.map((r) => ({
          _rowKey: r.adj_id,
          _searchText: makeSearchBlob(r),
          product: r.sku_name || r.sku_id,
          bin: r.zone_name ? `${r.bin_id} (${r.zone_name})` : r.bin_id,
          change: `${r.qty_change > 0 ? "+" : ""}${r.qty_change} units`,
          reason: r.reason || "—",
          status: r.status,
          created: formatIstDateTime(r.created_at, { short: true }),
          ref: r.adj_id,
        })),
      };

    case "disposal":
      return {
        columns: [
          { key: "product", label: "Product" },
          { key: "reqType", label: "Action" },
          { key: "qty", label: "Quantity", numeric: true },
          { key: "route", label: "Move" },
          { key: "reason", label: "Reason" },
          { key: "status", label: "Status", isStatus: true },
          { key: "ref", label: "Ref", mono: true },
        ],
        rows: records.map((r) => ({
          _rowKey: r.qdr_id,
          _searchText: makeSearchBlob(r),
          product: r.sku_name || r.sku_id,
          reqType: humanizeEnum(r.request_type),
          qty: `${r.qty} units`,
          route: `${r.bin_id} → ${r.target_bin_id || "—"}`,
          reason: r.note ? `${humanizeEnum(r.reason)} (${r.note})` : humanizeEnum(r.reason),
          status: r.status,
          ref: r.qdr_id,
        })),
      };

    case "transfer":
      return {
        columns: [
          { key: "product", label: "Product" },
          { key: "qty", label: "Quantity", numeric: true },
          { key: "route", label: "Transfer Route" },
          { key: "type", label: "Type" },
          { key: "status", label: "Status", isStatus: true },
          { key: "created", label: "Requested" },
          { key: "ref", label: "Ref", mono: true },
        ],
        rows: records.map((r) => ({
          _rowKey: r.trf_id,
          _searchText: makeSearchBlob(r),
          product: r.sku_name || r.sku_id,
          qty: `${r.qty} units`,
          route: `${r.from_loc === "WH-02" ? "Backup WH-02" : r.from_loc} → ${r.to_loc === "WH-02" ? "Backup WH-02" : r.to_loc}`,
          type: humanizeEnum(r.transfer_type),
          status: r.status,
          created: formatIstDateTime(r.created_at, { short: true }),
          ref: r.trf_id,
        })),
      };

    case "count":
      return {
        columns: [
          { key: "product", label: "Product" },
          { key: "bin", label: "Bin", mono: true },
          { key: "counter", label: "Counter" },
          { key: "expected", label: "System Qty", numeric: true },
          { key: "counted", label: "Counted Qty", numeric: true },
          { key: "status", label: "Status", isStatus: true },
          { key: "completed", label: "Completed" },
        ],
        rows: records.map((r) => ({
          _rowKey: r.cnt_id,
          _searchText: makeSearchBlob(r),
          product: r.sku_name || r.sku_id,
          bin: r.bin_id,
          counter: r.counter_name || r.counted_by || "Unassigned",
          expected: r.expected_qty ?? "—",
          counted: r.counted_qty ?? "—",
          status: r.status,
          completed: r.completed_at ? formatIstDateTime(r.completed_at, { short: true }) : "Pending",
        })),
      };

    case "discrepancy":
      return {
        columns: [
          { key: "supplier", label: "Supplier" },
          { key: "po", label: "PO Ref", mono: true },
          { key: "type", label: "Issue" },
          { key: "qty", label: "Units", numeric: true },
          { key: "notes", label: "Notes" },
          { key: "status", label: "Status", isStatus: true },
          { key: "logged", label: "Logged" },
        ],
        rows: records.map((r) => ({
          _rowKey: r.dsc_id,
          _searchText: makeSearchBlob(r),
          supplier: r.supplier_name || r.delivery_id,
          po: r.po_id || r.delivery_id,
          type: humanizeEnum(r.disc_type),
          qty: `${r.qty} units`,
          notes: r.notes || "—",
          status: r.status,
          logged: formatIstDateTime(r.created_at, { short: true }),
        })),
      };

    case "return":
      return {
        columns: [
          { key: "product", label: "Product" },
          { key: "customer", label: "Customer" },
          { key: "qty", label: "Quantity", numeric: true },
          { key: "reason", label: "Reason" },
          { key: "status", label: "Status", isStatus: true },
          { key: "returned", label: "Returned" },
          { key: "ref", label: "Ref", mono: true },
        ],
        rows: records.map((r) => ({
          _rowKey: r.rtn_id,
          _searchText: makeSearchBlob(r),
          product: r.sku_name || r.sku_id,
          customer: r.customer_name || r.order_id,
          qty: `${r.qty} units`,
          reason: humanizeEnum(r.reason),
          status: r.status,
          returned: formatIstDateTime(r.returned_at, { short: true }),
          ref: r.rtn_id,
        })),
      };

    case "sku":
      return {
        columns: [
          { key: "name", label: "Product" },
          { key: "available", label: "Available", numeric: true },
          { key: "usable", label: "Usable", numeric: true },
          { key: "reserved", label: "Reserved", numeric: true },
          { key: "onHand", label: "On Hand", numeric: true },
          { key: "minLevel", label: "Min Level", numeric: true },
          { key: "held", label: "Held / Staged" },
          { key: "stockState", label: "Stock Health", isStatus: true },
        ],
        rows: records.map((r) => {
          const heldParts = [];
          if (r.quarantined > 0) heldParts.push(`${r.quarantined} QTN`);
          if (r.expired > 0) heldParts.push(`${r.expired} EXP`);
          if (r.damaged > 0) heldParts.push(`${r.damaged} DMG`);
          if (r.return_pending > 0) heldParts.push(`${r.return_pending} RET`);
          if (r.on_hold > 0) heldParts.push(`${r.on_hold} HLD`);
          if (r.staged > 0) heldParts.push(`${r.staged} staged`);
          return {
            _rowKey: r.sku_id,
            _searchText: makeSearchBlob(r),
            name: r.name,
            available: `${r.available ?? 0}`,
            usable: `${r.usable ?? 0}`,
            reserved: `${r.reserved ?? 0}`,
            onHand: `${r.on_hand ?? 0}`,
            minLevel: `${r.min_level ?? 0}`,
            held: heldParts.length > 0 ? heldParts.join(", ") : "—",
            stockState: r.is_low ? "WARNING" : "OK",
          };
        }),
      };

    case "bin":
      return {
        columns: [
          { key: "bin", label: "Bin", mono: true },
          { key: "zone", label: "Zone" },
          { key: "type", label: "Zone Type" },
          { key: "product", label: "Assigned Product" },
          { key: "units", label: "Stock / Capacity", numeric: true },
          { key: "min", label: "Min Level", numeric: true },
          { key: "free", label: "Free Space", numeric: true },
        ],
        rows: records.map((r) => ({
          _rowKey: r.bin_id,
          _searchText: makeSearchBlob(r),
          bin: r.bin_id,
          zone: r.zone_name || r.zone_code,
          type: humanizeEnum(r.zone_type),
          product: r.home_sku_name || (r.home_sku_id ? r.home_sku_id : "Flexible reserve"),
          units: `${r.units ?? 0} / ${r.capacity_units ?? 0}`,
          min: r.min_units ? `${r.min_units}` : "—",
          free: `${r.free_units ?? 0}`,
        })),
      };

    case "staff":
      return {
        columns: [
          { key: "name", label: "Staff Member" },
          { key: "shift", label: "Shift" },
          { key: "roster", label: "Today Status", isStatus: true },
          { key: "skills", label: "Certified Skills" },
          { key: "offDay", label: "Weekly Off" },
        ],
        rows: records.map((r) => ({
          _rowKey: r.staff_id,
          _searchText: makeSearchBlob(r),
          name: r.full_name,
          shift: humanizeEnum(r.shift_code),
          roster: r.today_roster || "NOT_SCHEDULED",
          skills: r.skills
            ? r.skills
                .split(",")
                .map((s) => humanizeEnum(s.trim()))
                .join(", ")
            : "—",
          offDay: r.weekly_off_dow || "—",
        })),
      };

    default:
      return { columns: [], rows: records };
  }
}

function resolveNameInValue(val, entityNames) {
  if (!val) return "";
  const s = String(val);
  if (entityNames[s]) return entityNames[s];
  if (ACTION_TITLES[s]) return ACTION_TITLES[s];
  return s.replace(/\b(?:EMP|SKU|SUP|CAR|OPS|SO|DLV)-\d+\b/g, (id) => entityNames[id] || id);
}

/**
 * Formats sys_audit rows into a plain-English warehouse activity timeline.
 */
export function buildAuditTable(events = [], entityNames = {}, businessOnly = false) {
  const filtered = businessOnly
    ? events.filter((ev) => !["AGENT_CALL", "TOOL_CALL"].includes(ev.event_type))
    : events;

  if (filtered.length === 0) {
    return { columns: [], rows: [] };
  }

  const columns = [
    { key: "when", label: "When" },
    { key: "who", label: "Who" },
    { key: "event", label: "Event", isStatus: true },
    { key: "summary", label: "Activity Summary" },
    { key: "details", label: "Details" },
  ];

  const ACTOR_LABELS = {
    MANAGER: "Manager",
    SYSTEM: "System",
    AGENT: "Copilot AI",
    TOOL: "Tool Engine",
  };

  const EVENT_LABELS = {
    PREVIEW: "PENDING",
    APPROVED: "APPROVED",
    REJECTED: "REJECTED",
    REFUSED: "REFUSED",
    WRITE_OK: "COMMITTED",
    WRITE_FAILED: "WRITE_FAILED",
    SUPERSEDED: "SUPERSEDED",
    AGENT_CALL: "OK",
    TOOL_CALL: "OK",
  };

  const rows = filtered.map((ev) => {
    const det = ev.detail || {};
    const actor = ACTOR_LABELS[ev.actor] || humanizeEnum(ev.actor);
    const evType = ev.event_type;
    const actionLabel = ACTION_TITLES[det.action_code] || det.action_code || "";
    const targetName = resolveNameInValue(ev.entity_ref, entityNames);

    let summary = "";
    let details = "—";
    let statusBadge = EVENT_LABELS[evType] || evType;

    if (evType === "PREVIEW") {
      summary = `Prepared proposal: ${actionLabel || targetName}`;
      details = det.warnings?.length ? `${det.warnings.length} warning(s)` : "Awaiting manager approval";
    } else if (evType === "APPROVED") {
      summary = `Manager approved ${actionLabel || "proposal"}`;
      details = det.result_ref ? `Created ${resolveNameInValue(det.result_ref, entityNames)}` : targetName;
    } else if (evType === "REJECTED") {
      summary = `Manager rejected ${actionLabel || "proposal"}`;
      details = det.reason || "No warehouse records modified";
    } else if (evType === "REFUSED") {
      summary = "Proposal refused because warehouse state changed";
      details = det.reason || "—";
    } else if (evType === "SUPERSEDED") {
      summary = `Revised ${actionLabel || "proposal"}`;
      details = "Replaced by updated proposal";
    } else if (evType === "WRITE_OK") {
      summary = `Saved warehouse change (${targetName})`;
      const parts = [];
      if (det.recipient_id) parts.push(`Recipient: ${resolveNameInValue(det.recipient_id, entityNames)}`);
      if (det.operator || det.owner_id) parts.push(`Assigned: ${resolveNameInValue(det.operator || det.owner_id, entityNames)}`);
      if (det.sku_id) parts.push(`Product: ${resolveNameInValue(det.sku_id, entityNames)}`);
      if (det.qty) parts.push(`${det.qty} units`);
      if (det.count) parts.push(`${det.count} item(s)`);
      if (det.report_date) parts.push(`Date: ${formatIstDateTime(det.report_date)}`);
      details = parts.join(" · ") || "Committed atomically";
    } else if (evType === "WRITE_FAILED") {
      summary = `Failed to save ${actionLabel || targetName}`;
      details = det.error || "Rolled back cleanly";
    } else if (evType === "AGENT_CALL") {
      const role = humanizeEnum(det.role || ev.entity_ref || "AI");
      const model = det.model || "model";
      if (det.outcome === "ERROR") {
        statusBadge = "WARNING";
        summary = `${role} model error (${model}) — switched/retried`;
        details = String(det.error || "").slice(0, 120) || "Provider temporarily unavailable";
      } else {
        summary = `${role} turn completed (${model})`;
        const metrics = [];
        if (det.duration_ms) metrics.push(`${(det.duration_ms / 1000).toFixed(1)}s`);
        if (det.total_tokens) metrics.push(`${det.total_tokens} tokens`);
        details = metrics.join(", ") || "OK";
      }
    } else if (evType === "TOOL_CALL") {
      const refTool = ev.entity_ref;
      summary = TOOL_LABELS[refTool] || `Ran ${humanizeEnum(refTool)}`;
      if (det.outcome && det.outcome !== "ok" && det.outcome !== "ready") {
        statusBadge = "WARNING";
      }
      const args = det.args || {};
      const argBits = [];
      if (args.action_code) argBits.push(ACTION_TITLES[args.action_code] || args.action_code);
      if (args.actions && Array.isArray(args.actions)) argBits.push(`${args.actions.length} actions`);
      if (args.sku_id) argBits.push(resolveNameInValue(args.sku_id, entityNames));
      if (args.operator) argBits.push(resolveNameInValue(args.operator, entityNames));
      if (args.entity_type) argBits.push(humanizeEnum(args.entity_type));
      details = argBits.length > 0 ? `${argBits.join(", ")} (${det.outcome || "ok"})` : humanizeEnum(det.outcome || "ok");
    } else {
      summary = `${humanizeEnum(evType)}: ${targetName}`;
      details = Object.entries(det)
        .filter(([k]) => k !== "raw")
        .slice(0, 3)
        .map(([k, v]) => `${humanizeEnum(k)}: ${resolveNameInValue(typeof v === "object" ? JSON.stringify(v) : v, entityNames)}`)
        .join(", ") || "—";
    }

    return {
      _rowKey: ev.audit_id,
      _searchText: makeSearchBlob({ ...ev, summary, details }),
      when: formatIstDateTime(ev.ts, { short: true }),
      who: actor,
      event: statusBadge,
      summary,
      details,
    };
  });

  return { columns, rows };
}
