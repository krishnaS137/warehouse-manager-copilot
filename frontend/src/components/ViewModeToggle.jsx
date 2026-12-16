import React from "react";
import { Braces, Table } from "lucide-react";

/**
 * Shared Table / Raw JSON view switcher used across read-only operational tabs.
 */
export default function ViewModeToggle({ showRawJson, onToggle }) {
  return (
    <button
      type="button"
      className="btn-secondary btn-sm"
      onClick={onToggle}
      aria-pressed={showRawJson}
    >
      {showRawJson ? (
        <>
          <Table size={14} strokeWidth={2} aria-hidden="true" />
          <span>Table View</span>
        </>
      ) : (
        <>
          <Braces size={14} strokeWidth={2} aria-hidden="true" />
          <span>Raw JSON</span>
        </>
      )}
    </button>
  );
}
