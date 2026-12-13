"use client";

import { useEffect } from "react";
import { formatItems, formatPKR, intentLabel, type VoiceEntry } from "../lib/api";

type Props = {
  entry: VoiceEntry;
  saving: boolean;
  error: string | null;
  onConfirm: () => void;
  onCancel: () => void;
};

function intentClass(intent: VoiceEntry["intent"]) {
  if (intent === "ADD_UDHAAR") return "udhaar";
  if (intent === "RECORD_PAYMENT") return "payment";
  if (intent === "CHECK_BALANCE") return "check";
  return "unknown";
}

/** Shows the parsed entry so the shopkeeper can trust it before saving. */
export default function ConfirmModal({ entry, saving, error, onConfirm, onCancel }: Props) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !saving) onCancel();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel, saving]);

  const confidencePct = Math.round((entry.confidence_score ?? 0) * 100);
  const canSave =
    entry.intent !== "UNKNOWN" && !!entry.customer_name && entry.amount_pkr > 0 && !saving;

  return (
    <div className="overlay" role="dialog" aria-modal="true" aria-label="Voice entry confirm">
      <div className="sheet">
        <div className="sheet-grab" />
        <h2>Sun liya — check karen</h2>
        <span className={`badge ${intentClass(entry.intent)}`}>{intentLabel(entry.intent)}</span>

        <div className="confirm-grid">
          <div className="field">
            <p className="field-label">Customer</p>
            <p className="field-value">
              {entry.customer_name ?? "— naam nahi mila —"}
              {entry.customer_is_new && (
                <span style={{ fontSize: 13, color: "#86efac", marginLeft: 8 }}>naya</span>
              )}
            </p>
          </div>

          <div className="field">
            <p className="field-label">Raqam</p>
            <p className="field-value">{entry.amount_pkr > 0 ? formatPKR(entry.amount_pkr) : "—"}</p>
          </div>

          <div className="field">
            <p className="field-label">Cheezein</p>
            <p className="field-value small">
              {entry.items.length > 0 ? formatItems(entry.items) : "Koi cheez nahi"}
            </p>
          </div>

          {entry.current_balance_pkr !== null && entry.new_balance_pkr !== null && (
            <div className="field">
              <p className="field-label">Baqaya</p>
              <p className="field-value small">
                {formatPKR(entry.current_balance_pkr)} → <strong>{formatPKR(entry.new_balance_pkr)}</strong>
              </p>
            </div>
          )}
        </div>

        <div className={`confidence${confidencePct < 60 ? " low" : ""}`}>
          <span>Yaqeen {confidencePct}%</span>
          <span className="bar">
            <i style={{ width: `${Math.max(4, confidencePct)}%` }} />
          </span>
          <span>{entry.parser}</span>
        </div>

        {entry.warnings.map((warning) => (
          <p className="warn" key={warning}>
            {warning}
          </p>
        ))}

        {error && <p className="warn">{error}</p>}

        <p className="transcript">
          <strong>Awaz:</strong> {entry.transcript || "(khali)"}
        </p>

        <div className="actions">
          <button type="button" className="btn primary" onClick={onConfirm} disabled={!canSave}>
            {saving ? "Save ho raha hai…" : "✓ Theek Hai (Save)"}
          </button>
          <button type="button" className="btn danger" onClick={onCancel} disabled={saving}>
            ✕ Ghalat Hai (Cancel)
          </button>
        </div>
      </div>
    </div>
  );
}
