import React, { useMemo } from "react";
import { AlertCircle, Lightbulb } from "lucide-react";
import { INSIGHT_LABELS } from "../constants/warehouse.js";
import {
  ACTION_TITLES,
  buildInsightTable,
  formatIstDateTime,
  humanizeEnum,
} from "../utils/humanize.js";
import DataTable from "./DataTable.jsx";
import StatusPill from "./StatusPill.jsx";
import ViewModeToggle from "./ViewModeToggle.jsx";

function InsightHighlights({ code, insightData }) {
  const m = insightData?.metrics;
  if (!m) return null;

  if (code === "INS-08" && (m.team || m.prior_7d_team)) {
    const team = m.team || {};
    const avg = m.prior_7d_team || {};
    return (
      <div className="insight-highlights">
        <div className="highlight-card">
          <span className="highlight-label">Yesterday Team Picking</span>
          <strong className="highlight-val">
            {team.units ?? 0} units across {Number(team.hours_logged ?? 0).toFixed(1)} hrs
          </strong>
          <span className="highlight-sub">
            Rate: {team.units_per_hour != null ? `${team.units_per_hour} u/hr` : "Not enough logged hours"} · Accuracy:{" "}
            {team.accuracy_pct != null ? `${team.accuracy_pct}%` : "n/a"}
          </span>
        </div>
        <div className="highlight-card">
          <span className="highlight-label">Prior 7-Day Team Baseline</span>
          <strong className="highlight-val">
            {avg.units ?? 0} units across {Number(avg.hours_logged ?? 0).toFixed(1)} hrs
          </strong>
          <span className="highlight-sub">
            Rate: {avg.units_per_hour != null ? `${avg.units_per_hour} u/hr` : "n/a"} (target {m.standard_rate_per_hour ?? 60} u/hr) · Accuracy:{" "}
            {avg.accuracy_pct != null ? `${avg.accuracy_pct}%` : "n/a"}
          </span>
        </div>
      </div>
    );
  }

  if (code === "INS-05" && Array.isArray(m.held_zones) && m.held_zones.length > 0) {
    return (
      <div className="insight-highlights">
        {m.held_zones.map((hz) => (
          <div key={hz.zone_code} className="highlight-card">
            <span className="highlight-label">Held Zone ({humanizeEnum(hz.zone_type)})</span>
            <strong className="highlight-val">
              {hz.zone_code}: {Number(hz.fill_pct ?? 0).toFixed(1)}% full
            </strong>
            <span className="highlight-sub">
              {hz.units} / {hz.capacity_units} units ({hz.bins_occupied}/{hz.bins_total} bins used)
            </span>
          </div>
        ))}
      </div>
    );
  }

  if (code === "INS-06" && Array.isArray(m.expired_items) && m.expired_items.length > 0) {
    return (
      <div className="warn-box" role="note">
        <AlertCircle size={16} strokeWidth={2} aria-hidden="true" className="warn-box-icon" />
        <div className="warn-box-lines">
          <strong>Already Expired Stock ({m.expired_items.length}):</strong>
          {m.expired_items.map((ex, i) => (
            <div key={i}>
              {ex.sku_name || ex.sku_id} — {ex.qty} units in {ex.bin_id} (expired {formatIstDateTime(ex.expiry_date)})
            </div>
          ))}
        </div>
      </div>
    );
  }

  return null;
}

/**
 * Deterministic No-AI insights explorer (INS-01 through INS-10) with human-readable columns and summaries.
 */
export default function InsightsView({
  insightCode,
  insightData,
  showRawJson,
  onSelectCode,
  onToggleRawJson,
}) {
  const { columns, rows } = useMemo(
    () => buildInsightTable(insightCode, insightData?.items || []),
    [insightCode, insightData]
  );

  return (
    <main id="main-workspace" className="panel-card">
      <div className="panel-toolbar">
        <div>
          <h1>Deterministic Insights (No-AI Read Mode)</h1>
          <p className="muted">
            Computed directly by Python and SQLite; remains fully available even during LLM outages.
          </p>
        </div>
        <div className="toolbar-controls">
          <label htmlFor="insight-select" className="sr-only">
            Select insight report
          </label>
          <select
            id="insight-select"
            value={insightCode}
            onChange={(e) => onSelectCode(e.target.value)}
          >
            {Object.entries(INSIGHT_LABELS).map(([code, lbl]) => (
              <option key={code} value={code}>
                {code} — {lbl}
              </option>
            ))}
          </select>
          <ViewModeToggle showRawJson={showRawJson} onToggle={onToggleRawJson} />
        </div>
      </div>

      <div className="insight-chips" role="tablist" aria-label="Quick insight selector">
        {Object.entries(INSIGHT_LABELS).map(([code, lbl]) => {
          const active = code === insightCode;
          return (
            <button
              key={code}
              type="button"
              role="tab"
              aria-selected={active}
              className={`insight-chip ${active ? "active" : ""}`}
              onClick={() => onSelectCode(code)}
              title={lbl}
            >
              <span className="mono">{code}</span>
              <span className="insight-chip-lbl">{lbl}</span>
            </button>
          );
        })}
      </div>

      {insightData && (
        <>
          <div className="insight-meta-bar">
            <StatusPill value={insightData.status} />
            <span title={insightData.as_of}>
              Updated: <strong>{formatIstDateTime(insightData.as_of)}</strong>
            </span>
            <span className="insight-rule">{insightData.rule_description}</span>
          </div>

          <InsightHighlights code={insightCode} insightData={insightData} />

          {insightData.missing?.length > 0 && (
            <div className="warn-box" role="note">
              <AlertCircle size={16} strokeWidth={2} aria-hidden="true" className="warn-box-icon" />
              <div className="warn-box-lines">
                <strong>Missing / Unassessed Notes:</strong>
                {insightData.missing.map((m, i) => (
                  <div key={i}>• {m}</div>
                ))}
              </div>
            </div>
          )}

          {insightData.recommendations?.length > 0 && (
            <div className="rec-strip" aria-label="Recommended actions">
              {insightData.recommendations.map((rec, i) => (
                <div key={i} className="rec-card">
                  <Lightbulb size={15} strokeWidth={2} aria-hidden="true" className="rec-icon" />
                  <span className="act-badge">{ACTION_TITLES[rec.action_code] || rec.action_code}</span>
                  <span>{rec.reason}</span>
                </div>
              ))}
            </div>
          )}

          {showRawJson ? (
            <pre className="json-view">{JSON.stringify(insightData, null, 2)}</pre>
          ) : (
            <DataTable
              key={insightCode}
              columns={columns}
              rows={rows}
              emptyMessage={
                insightCode === "INS-08"
                  ? "No individual picker hours logged yesterday — review the team summary cards above."
                  : "No items flagged for this report."
              }
            />
          )}
        </>
      )}
    </main>
  );
}
