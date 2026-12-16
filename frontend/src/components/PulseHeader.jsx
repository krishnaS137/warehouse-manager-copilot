import React from "react";
import {
  AlertOctagon,
  Clock,
  Menu,
  PackageMinus,
  ShieldAlert,
  Truck,
} from "lucide-react";

const PULSE_ITEMS = [
  {
    key: "priorities",
    code: "INS-10",
    label: "Priority Risks",
    icon: ShieldAlert,
    alertTone: "danger",
  },
  {
    key: "overdue",
    code: "INS-01",
    label: "Overdue Inbound",
    icon: Truck,
    alertTone: "warn",
  },
  {
    key: "atRisk",
    code: "INS-03",
    label: "At-Risk Orders",
    icon: AlertOctagon,
    alertTone: "danger",
  },
  {
    key: "lowBins",
    code: "INS-04",
    label: "Low Pick Bins",
    icon: PackageMinus,
    alertTone: "warn",
  },
];

/**
 * Top operational KPI strip with clickable jump-to-insight chips and server IST date indicator.
 */
export default function PulseHeader({
  pulse,
  health,
  onSelectInsight,
  onOpenMobileNav,
  mobileNavOpen,
}) {
  return (
    <header className="header-bar">
      <div className="header-left">
        <button
          type="button"
          className="mobile-menu-btn"
          onClick={onOpenMobileNav}
          aria-expanded={mobileNavOpen}
          aria-controls="ops-sidebar"
          aria-label="Open navigation menu"
        >
          <Menu size={18} aria-hidden="true" />
          <span>Menu</span>
        </button>

        <div className="pulse-strip" role="group" aria-label="Operational KPI Pulse">
          {PULSE_ITEMS.map((item) => {
            const Icon = item.icon;
            const count = pulse[item.key] ?? 0;
            const hasAlert = count > 0;
            return (
              <button
                key={item.key}
                type="button"
                className={`pulse-chip ${hasAlert ? `pulse-${item.alertTone}` : "pulse-clear"}`}
                onClick={() => onSelectInsight(item.code)}
                title={`View ${item.label} (${item.code})`}
              >
                <span className="pulse-icon-wrap" aria-hidden="true">
                  <Icon size={15} strokeWidth={2} />
                </span>
                <span className="pulse-copy">
                  <span className="pulse-num">{count}</span>
                  <span className="pulse-lbl">{item.label}</span>
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {health && (
        <div className="clock-pill" title={`Server instant: ${health.as_of}`}>
          <span className="status-dot" aria-hidden="true" />
          <Clock size={14} strokeWidth={2} aria-hidden="true" className="clock-icon" />
          <span>
            IST Date: <strong className="mono">{health.business_date}</strong>
          </span>
        </div>
      )}
    </header>
  );
}
