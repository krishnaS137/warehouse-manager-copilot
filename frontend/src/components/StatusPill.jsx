import React from "react";
import { AlertTriangle, CheckCircle2, Minus, XCircle } from "lucide-react";
import { humanizeEnum } from "../utils/humanize.js";

const OK_STATUSES = new Set([
  "OK",
  "DONE",
  "APPROVED",
  "PASS",
  "FULFILLED",
  "DISPATCHED",
  "RECEIVED",
  "COMPLETED",
  "AVAILABLE",
  "ON_SHIFT",
  "SENT",
  "COMMITTED",
  "BOOKED",
]);

const WARN_STATUSES = new Set([
  "PENDING",
  "WARNING",
  "OPEN",
  "IN_PROGRESS",
  "PICKING",
  "PACKING",
  "SCHEDULED",
  "MEDIUM",
  "HIGH",
  "PARTIAL",
  "UNASSESSED",
  "SUPERSEDED",
  "RETURN_PENDING",
]);

const DANGER_STATUSES = new Set([
  "CRITICAL",
  "URGENT",
  "OVERLOADED",
  "UNDERSTAFFED",
  "FAIL",
  "EXPIRED",
  "REFUSED",
  "REJECTED",
  "BLOCKED",
  "ESCALATED",
  "WRITE_FAILED",
  "HOLD",
]);

const DISPLAY_OVERRIDES = {
  OK: "OK",
  WRITE_FAILED: "Failed",
};

export function getStatusTone(value) {
  const normalized = String(value || "")
    .trim()
    .toUpperCase()
    .replace(/\s+/g, "_");
  if (OK_STATUSES.has(normalized)) return "ok";
  if (WARN_STATUSES.has(normalized)) return "warn";
  if (DANGER_STATUSES.has(normalized)) return "danger";
  return "neutral";
}

function ToneIcon({ tone }) {
  const props = { size: 12, strokeWidth: 2.2, "aria-hidden": "true", className: "pill-icon" };
  if (tone === "ok") return <CheckCircle2 {...props} />;
  if (tone === "warn") return <AlertTriangle {...props} />;
  if (tone === "danger") return <XCircle {...props} />;
  return <Minus {...props} />;
}

/**
 * Semantic status pill pairing color with iconography and readable sentence/title labels.
 */
export default function StatusPill({ value }) {
  const tone = getStatusTone(value);
  const raw = String(value ?? "—").trim();
  const key = raw.toUpperCase().replace(/\s+/g, "_");
  const display = DISPLAY_OVERRIDES[key] || humanizeEnum(raw);
  return (
    <span className={`pill pill-${tone}`} title={raw !== display ? raw : undefined}>
      <ToneIcon tone={tone} />
      <span>{display}</span>
    </span>
  );
}
