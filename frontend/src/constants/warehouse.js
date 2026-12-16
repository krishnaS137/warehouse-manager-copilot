export const STARTER_PROMPTS = [
  { label: "Morning Briefing", code: "INS-10", text: "What should I address first today?" },
  { label: "Low Stock & Bins", code: "INS-04", text: "Which picking bins are low on stock?" },
  { label: "Inbound Deliveries", code: "INS-01", text: "How many inbound deliveries are due or overdue today?" },
  { label: "At-Risk Orders", code: "INS-03", text: "Which outbound orders are at risk of missing dispatch deadlines?" },
  { label: "Shift Staffing", code: "INS-09", text: "Are any shifts understaffed or overloaded?" },
  { label: "Ageing & Expiry", code: "INS-06", text: "Which stock is ageing, slow-moving, or nearing expiry?" },
];

export const INSIGHT_LABELS = {
  "INS-01": "Inbound Deliveries",
  "INS-02": "Yesterday vs Plan",
  "INS-03": "At-Risk Outbound Orders",
  "INS-04": "Low SKUs & Pick Bins",
  "INS-05": "Zone Storage Capacity",
  "INS-06": "Ageing & Expiry Stock",
  "INS-07": "Cycle Count Discrepancies",
  "INS-08": "Picking Efficiency",
  "INS-09": "Shift Staffing & Workload",
  "INS-10": "Operational Priorities",
};

export const RECORD_KINDS = [
  { id: "task", label: "Tasks" },
  { id: "ticket", label: "Tickets" },
  { id: "order", label: "Outbound Orders" },
  { id: "delivery", label: "Inbound Deliveries" },
  { id: "appointment", label: "Dock Appointments" },
  { id: "dispatch_slot", label: "Dispatch Slots" },
  { id: "handover", label: "Handovers" },
  { id: "adjustment", label: "Adjustments" },
  { id: "disposal", label: "Quarantine / Disposal" },
  { id: "transfer", label: "Transfers" },
  { id: "count", label: "Cycle Counts" },
  { id: "discrepancy", label: "Discrepancies" },
  { id: "return", label: "Returns" },
  { id: "sku", label: "SKU Inventory" },
  { id: "bin", label: "Bins" },
  { id: "staff", label: "Staff Roster" },
];

export const NAV_ITEMS = [
  { id: "chat", label: "Copilot Chat" },
  { id: "insights", label: "Live Insights (10)" },
  { id: "records", label: "Warehouse Records" },
  { id: "outbox", label: "Mock Outbox" },
  { id: "audit", label: "Audit Trace" },
];

export const SAFETY_BOUNDARIES = [
  "Read-only Insights Agent",
  "Human UI Approval Gate",
  "Deterministic Code Math",
  "WH-01 + WH-02 Transfers",
];
