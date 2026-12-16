import React from "react";
import { AlertTriangle, CheckCircle2, Info, X, XCircle } from "lucide-react";

const TOAST_ICONS = {
  success: CheckCircle2,
  warn: AlertTriangle,
  error: XCircle,
  info: Info,
};

/**
 * Polite live-region status banner for action commits, stale-state refusals, and errors.
 */
export default function ToastBanner({ toast, onDismiss }) {
  if (!toast) return null;
  const Icon = TOAST_ICONS[toast.type] || Info;

  return (
    <div className={`toast toast-${toast.type}`} role="status" aria-live="polite">
      <div className="toast-content">
        <Icon size={17} strokeWidth={2} aria-hidden="true" className="toast-icon" />
        <span>{toast.text}</span>
      </div>
      <button
        type="button"
        className="toast-close"
        onClick={onDismiss}
        aria-label="Dismiss notification"
      >
        <X size={16} strokeWidth={2} aria-hidden="true" />
      </button>
    </div>
  );
}
