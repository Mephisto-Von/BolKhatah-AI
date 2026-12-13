"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ApiError,
  api,
  formatPKR,
  type CustomerHistory,
  type TransactionRow,
  type TxType,
} from "../lib/api";

type Props = {
  customerId: number;
  customerName: string;
  onClose: () => void;
  onChanged: () => void;
};

function when(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString("en-PK", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export default function HistoryModal({ customerId, customerName, onClose, onChanged }: Props) {
  const [data, setData] = useState<CustomerHistory | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [amount, setAmount] = useState("");
  const [type, setType] = useState<TxType>("UDHAAR_GIVEN");
  const [itemsText, setItemsText] = useState("");

  const load = useCallback(async () => {
    try {
      setData(await api.history(customerId));
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "History load nahi hui.");
    }
  }, [customerId]);

  useEffect(() => {
    void load();
  }, [load]);

  const startEdit = (tx: TransactionRow) => {
    setEditingId(tx.id);
    setAmount(String(tx.amount_pkr));
    setType(tx.type);
    setItemsText(tx.items_summary ?? "");
    setError(null);
  };

  const save = async (tx: TransactionRow) => {
    const value = Number(amount);
    if (!Number.isFinite(value) || value <= 0) {
      setError("Raqam 0 se zyada likhen.");
      return;
    }
    setBusyId(tx.id);
    try {
      await api.editTransaction(tx.id, {
        amount_pkr: value,
        type,
        items_summary: itemsText.trim() || null,
      });
      setEditingId(null);
      await load();
      onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Tabdeeli save nahi hui.");
    } finally {
      setBusyId(null);
    }
  };

  const remove = async (tx: TransactionRow) => {
    const ok = window.confirm(
      `Yeh entry delete karen?\n${tx.type === "UDHAAR_GIVEN" ? "Udhaar" : "Wasooli"} ${formatPKR(tx.amount_pkr)}`
    );
    if (!ok) return;
    setBusyId(tx.id);
    try {
      await api.deleteTransaction(tx.id);
      await load();
      onChanged();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Entry delete nahi hui.");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="sheet-backdrop" role="dialog" aria-modal="true" aria-label={`${customerName} ka khata`}>
      <div className="sheet">
        <div className="sheet-head">
          <div>
            <h2>{data?.customer_name ?? customerName}</h2>
            <p className="sheet-balance">
              Baqaya: <strong>{formatPKR(data?.balance_pkr ?? 0)}</strong>
            </p>
          </div>
          <button type="button" className="sheet-close" onClick={onClose} aria-label="Band karen">
            ✕
          </button>
        </div>

        {error && <p className="login-error">{error}</p>}

        {!data && !error && <p className="empty">Load ho raha hai…</p>}
        {data && data.transactions.length === 0 && (
          <p className="empty">Is customer ki koi entry nahi.</p>
        )}

        <ul className="tx-list">
          {data?.transactions.map((tx) => {
            const udhaar = tx.type === "UDHAAR_GIVEN";
            const isEditing = editingId === tx.id;
            return (
              <li className="tx-row" key={tx.id}>
                <div className="tx-main">
                  <p className={`tx-amount ${udhaar ? "due" : "clear"}`}>
                    {udhaar ? "+" : "−"} {formatPKR(tx.amount_pkr)}
                  </p>
                  <p className="tx-meta">
                    {udhaar ? "Udhaar" : "Wasooli"} · {when(tx.created_at)}
                  </p>
                  {tx.items_summary && <p className="tx-items">{tx.items_summary}</p>}
                </div>

                {isEditing ? (
                  <div className="tx-edit">
                    <select
                      value={type}
                      onChange={(event) => setType(event.target.value as TxType)}
                      aria-label="Qism"
                    >
                      <option value="UDHAAR_GIVEN">Udhaar</option>
                      <option value="PAYMENT_RECEIVED">Wasooli</option>
                    </select>
                    <input
                      value={amount}
                      onChange={(event) => setAmount(event.target.value)}
                      inputMode="decimal"
                      aria-label="Raqam"
                    />
                    <input
                      value={itemsText}
                      onChange={(event) => setItemsText(event.target.value)}
                      aria-label="Cheezen (maslan 2 kg Chawal, 1 liter Tel)"
                      placeholder="Cheezen: 2 kg Chawal, 1 liter Tel"
                    />
                    <div className="tx-edit-actions">
                      <button
                        type="button"
                        className="btn"
                        disabled={busyId === tx.id}
                        onClick={() => void save(tx)}
                      >
                        Save
                      </button>
                      <button type="button" className="btn ghost" onClick={() => setEditingId(null)}>
                        Cancel
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="tx-actions">
                    <button
                      type="button"
                      className="icon-btn"
                      onClick={() => startEdit(tx)}
                      aria-label="Entry edit karen"
                    >
                      ✏️
                    </button>
                    <button
                      type="button"
                      className="icon-btn"
                      disabled={busyId === tx.id}
                      onClick={() => void remove(tx)}
                      aria-label="Entry delete karen"
                    >
                      🗑
                    </button>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
}
