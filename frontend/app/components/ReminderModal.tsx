"use client";

import { formatPKR, type Reminder } from "../lib/api";

type Props = {
  reminder: Reminder;
  onClose: () => void;
};

/** Shows the WhatsApp message first. The app never sends it by itself. */
export default function ReminderModal({ reminder, onClose }: Props) {
  return (
    <div className="sheet-backdrop" role="dialog" aria-modal="true" aria-label="WhatsApp reminder">
      <div className="sheet">
        <div className="sheet-head">
          <div>
            <h2>{reminder.customer_name}</h2>
            <p className="sheet-balance">
              Baqaya: <strong>{formatPKR(reminder.balance_pkr)}</strong>
            </p>
          </div>
          <button type="button" className="sheet-close" onClick={onClose} aria-label="Band karen">
            ✕
          </button>
        </div>

        <p className="reminder-phone">
          {reminder.has_phone
            ? `WhatsApp: ${reminder.phone_number}`
            : "Phone number nahi hai — WhatsApp mein contact khud chunen."}
        </p>

        <pre className="reminder-text" dir="auto">
          {reminder.message}
        </pre>

        <a
          className="btn"
          href={reminder.whatsapp_url}
          target="_blank"
          rel="noopener noreferrer"
          onClick={onClose}
        >
          WhatsApp kholein
        </a>
        <p className="backup-note">
          App khud kuch nahi bhejti. WhatsApp khulega, wahan Send dabayen.
        </p>
      </div>
    </div>
  );
}
