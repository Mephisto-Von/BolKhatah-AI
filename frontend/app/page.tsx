"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import ConfirmModal from "./components/ConfirmModal";
import HistoryModal from "./components/HistoryModal";
import ReminderModal from "./components/ReminderModal";
import { setSpeechEnabled, speak, speechEnabled, spokenPreview, spokenSaved } from "./lib/speech";
import MicButton from "./components/MicButton";
import { saveBackupNatively, shareBackupNatively } from "./lib/nativeBackup";
import {
  ApiError,
  api,
  apiBase,
  resetApiBase,
  setApiBase,
  formatPKR,
  getToken,
  type Customer,
  type Reminder,
  type Summary,
  type VoiceEntry,
} from "./lib/api";

const SAMPLE_PHRASES = [
  "Ali bhai ke naam 1500 rupay 5 kilo chawal",
  "Usman ne 800 rupay jama karwa diye",
  "Bilal ke naam dedh hazar rupay ka udhaar",
  "dhai sau rupay Farhan se wasool ho gaye",
];

type Toast = { message: string; detail?: string; kind: "ok" | "error" };

export default function HomePage() {
  const [summary, setSummary] = useState<Summary | null>(null);
  const [customers, setCustomers] = useState<Customer[]>([]);
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [preview, setPreview] = useState<VoiceEntry | null>(null);
  const [saving, setSaving] = useState(false);
  const [modalError, setModalError] = useState<string | null>(null);
  const [toast, setToast] = useState<Toast | null>(null);
  const [online, setOnline] = useState(true);
  const [authed, setAuthed] = useState(false);
  const [shopUser, setShopUser] = useState("");
  const [shopPass, setShopPass] = useState("");
  const [loginBusy, setLoginBusy] = useState(false);
  const [loginError, setLoginError] = useState<string | null>(null);
  const [showText, setShowText] = useState(false);
  const [text, setText] = useState("");
  const [historyFor, setHistoryFor] = useState<Customer | null>(null);
  const [speaker, setSpeaker] = useState(false);
  const [reminderFor, setReminderFor] = useState<Reminder | null>(null);
  const [showSettings, setShowSettings] = useState(false);
  const [serverUrl, setServerUrl] = useState("");
  const [showOpening, setShowOpening] = useState(false);
  const [openingText, setOpeningText] = useState("");
  const [openingBusy, setOpeningBusy] = useState(false);
  const toastTimer = useRef<number | null>(null);

  const notify = useCallback((next: Toast) => {
    setToast(next);
    if (toastTimer.current) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), next.kind === "error" ? 7000 : 5000);
  }, []);

  const load = useCallback(async (query: string) => {
    try {
      const [summaryData, customerData] = await Promise.all([api.summary(), api.customers(query)]);
      setSummary(summaryData);
      setCustomers(customerData);
      setOnline(true);
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        setAuthed(false);
        return;
      }
      setOnline(false);
      const message = error instanceof ApiError ? error.message : "Data load nahi hua.";
      notify({ message, detail: "Backend start karen: uvicorn app.main:app --reload", kind: "error" });
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    setAuthed(Boolean(getToken()));
    setSpeaker(speechEnabled());
    setServerUrl(apiBase());
  }, []);

  useEffect(() => {
    if (authed) void load("");
  }, [authed, load]);

  // Debounced customer search.
  useEffect(() => {
    const timer = window.setTimeout(() => {
      void (async () => {
        try {
          setCustomers(await api.customers(search));
          setOnline(true);
        } catch {
          setOnline(false);
        }
      })();
    }, 300);
    return () => window.clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    return () => {
      if (toastTimer.current) window.clearTimeout(toastTimer.current);
    };
  }, []);

  const handleAudio = useCallback(
    async (blob: Blob, filename: string) => {
      setModalError(null);
      try {
        const entry = await api.voiceEntry(blob, filename);
        setPreview(entry);
        speak(spokenPreview(entry));
      } catch (error) {
        const message =
          error instanceof ApiError && error.code === "stt_not_configured"
            ? "Awaz abhi kaam nahi kar rahi. Neeche text mein likhen."
            : error instanceof ApiError
              ? error.message
              : "Awaz process nahi hui.";
        notify({ message, kind: "error" });
      }
    },
    [notify]
  );

  const handleTextSubmit = useCallback(
    async (transcript: string) => {
      if (!transcript.trim()) return;
      setModalError(null);
      try {
        const entry = await api.voiceEntryText(transcript.trim());
        setPreview(entry);
        speak(spokenPreview(entry));
        setText("");
      } catch (error) {
        const message = error instanceof ApiError ? error.message : "Jumla process nahi hua.";
        notify({ message, kind: "error" });
      }
    },
    [notify]
  );

  const handleConfirm = useCallback(async () => {
    if (!preview) return;
    setSaving(true);
    setModalError(null);
    try {
      const saved = await api.commit(preview);
      setPreview(null);
      speak(spokenSaved(saved));
      notify({
        message: saved.confirmation_message_urdu || "Khata update ho gaya.",
        detail: summary ? `${saved.customer_name} — ${formatPKR(saved.new_balance_pkr ?? 0)} baqaya` : undefined,
        kind: "ok",
      });
      await load(search);
    } catch (error) {
      const message = error instanceof ApiError ? error.message : "Save nahi hua.";
      setModalError(message);
    } finally {
      setSaving(false);
    }
  }, [load, notify, preview, search, summary]);

  const handleReminder = useCallback(
    async (customer: Customer) => {
      if (customer.total_balance_pkr <= 0) {
        notify({ message: `${customer.name} ka koi udhaar baqi nahi hai.`, kind: "ok" });
        return;
      }
      try {
        // Show the message first; the shopkeeper opens WhatsApp and presses Send.
        setReminderFor(await api.reminder(customer.id));
      } catch (error) {
        const message = error instanceof ApiError ? error.message : "Reminder nahi bana.";
        notify({ message, kind: "error" });
      }
    },
    [notify]
  );

  const getBackupFile = useCallback(async () => {
    const data = await api.backup();
    return {
      content: JSON.stringify(data, null, 2),
      filename: `bolkhata-backup-${new Date().toISOString().slice(0, 10)}.json`,
    };
  }, []);

  const handleBackup = useCallback(async () => {
    try {
      const { content, filename } = await getBackupFile();
      // Android app: the WebView does not save a download link. The native
      // helper puts the file in the phone Download folder instead.
      const saved = await saveBackupNatively(filename, content);
      if (saved) {
        notify({
          message: `Backup file save ho gayi: ${saved.filename}`,
          detail: "File phone ke Download folder mein hai. Ise sambhal kar rakhen.",
          kind: "ok",
        });
        return;
      }
      // Browser fallback.
      const blob = new Blob([content], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(url);
      notify({ message: "Backup file download ho gayi. Ise sambhal kar rakhen.", kind: "ok" });
    } catch (error) {
      notify({ message: error instanceof ApiError ? error.message : "Backup nahi bani.", kind: "error" });
    }
  }, [getBackupFile, notify]);

  const handleShareBackup = useCallback(async () => {
    try {
      const { content, filename } = await getBackupFile();
      const shared = await shareBackupNatively(filename, content);
      if (!shared) {
        notify({ message: "Share sirf phone app mein kaam karta hai.", kind: "error" });
      }
    } catch (error) {
      notify({ message: error instanceof ApiError ? error.message : "Backup share nahi hua.", kind: "error" });
    }
  }, [getBackupFile, notify]);

  const handleRestore = useCallback(
    async (event: React.ChangeEvent<HTMLInputElement>) => {
      const file = event.target.files?.[0];
      event.target.value = "";
      if (!file) return;
      const current = summary
        ? `${summary.customers_count} customers, ${formatPKR(summary.total_receivable_pkr)} baqaya.`
        : "khata load nahi hua.";
      const ok = window.confirm(
        `"${file.name}" load karen?\n\n` +
          `Mojooda khata: ${current}\n` +
          "Yeh khata is file se poora badal jayega.\n\n" +
          "Pehle backup banayen (Backup download karen), taake purana khata wapas aa sake."
      );
      if (!ok) return;
      try {
        const payload = JSON.parse(await file.text());
        const result = await api.restore(payload);
        await load(search);
        notify({
          message: `Backup load ho gaya: ${result.customers} customers, ${result.transactions} entries.`,
          kind: "ok",
        });
      } catch (error) {
        notify({
          message: error instanceof ApiError ? error.message : "Backup load nahi hua. File theek hai?",
          kind: "error",
        });
      }
    },
    [load, notify, search, summary]
  );

  const handleOpeningImport = useCallback(
    async (event: React.FormEvent) => {
      event.preventDefault();
      const rows: { name: string; opening_balance_pkr: number; phone_number?: string }[] = [];
      for (const rawLine of openingText.split(/\r?\n/)) {
        const line = rawLine.trim();
        if (!line) continue;
        const parts = line.split(",").map((part) => part.trim());
        const name = parts[0] ?? "";
        const amount = Number((parts[1] ?? "").replace(/,/g, ""));
        if (!name || !Number.isFinite(amount)) {
          notify({
            message: "Har line is tarah likhen: Naam, raqam. Phone ho to teesra hissa: Naam, raqam, phone",
            kind: "error",
          });
          return;
        }
        rows.push({ name, opening_balance_pkr: amount, phone_number: parts[2] || undefined });
      }
      if (!rows.length) return;
      setOpeningBusy(true);
      try {
        const result = await api.openingCustomers(rows);
        setOpeningText("");
        setShowOpening(false);
        await load(search);
        notify({
          message: `Purana khata load ho gaya: ${result.customers_added} customers, ${formatPKR(result.total_receivable_pkr)} baqaya.`,
          detail: result.skipped.length ? `Pehle se mojood (skip): ${result.skipped.join(", ")}` : undefined,
          kind: "ok",
        });
      } catch (error) {
        notify({
          message: error instanceof ApiError ? error.message : "Purana khata load nahi hua.",
          kind: "error",
        });
      } finally {
        setOpeningBusy(false);
      }
    },
    [load, notify, openingText, search]
  );

  const handleLogin = useCallback(
    async (event: React.FormEvent) => {
      event.preventDefault();
      setLoginBusy(true);
      setLoginError(null);
      try {
        await api.login(shopUser.trim(), shopPass);
        setShopPass("");
        setAuthed(true);
      } catch (error) {
        setLoginError(error instanceof ApiError ? error.message : "Login nahi hua. Backend chal raha hai?");
      } finally {
        setLoginBusy(false);
      }
    },
    [shopPass, shopUser]
  );

  const totalUdhaar = summary?.total_receivable_pkr ?? 0;
  const todayCollected = summary?.today_collected_pkr ?? 0;
  const dueCount = summary?.udhaar_customers_count ?? 0;

  const visibleCustomers = useMemo(() => {
    if (!search.trim()) return customers;
    const q = search.trim().toLowerCase();
    return customers.filter((c) => c.name.toLowerCase().includes(q));
  }, [customers, search]);

  const settingsCard = showSettings ? (
    <section className="settings-card">
      <h3>Server address</h3>
      <p className="login-hint">Jis PC par backend chal raha hai uska address dalen.</p>
      <input
        value={serverUrl}
        onChange={(event) => setServerUrl(event.target.value)}
        placeholder="http://192.168.1.11:8000"
        autoCapitalize="none"
        aria-label="Server address"
      />
      <div className="settings-actions">
        <button
          type="button"
          className="btn"
          onClick={() => {
            setApiBase(serverUrl);
            setShowSettings(false);
            notify({ message: "Server address save ho gaya. Khata dobara load ho raha hai.", kind: "ok" });
            if (authed) void load("");
          }}
        >
          Save karen
        </button>
        <button
          type="button"
          className="btn ghost"
          onClick={() => {
            resetApiBase();
            setServerUrl(apiBase());
            setShowSettings(false);
            notify({ message: "Default address use hoga.", kind: "ok" });
          }}
        >
          Reset
        </button>
      </div>
      <p className="backup-note">Abhi ka address: {apiBase()}</p>
    </section>
  ) : null;

  if (!authed) {
    return (
      <main className="app">
        <header className="topbar">
          <div className="brand">
            <div className="logo" aria-hidden="true">
              📒
            </div>
                      <div style={{ minWidth: 0 }}>
            <h1 className="shop-name">BolKhata AI</h1>
            <p className="shop-sub urdu">بول کھاتہ — آواز سے کھاتہ</p>
          </div>
        </div>
        <button
          type="button"
          className="logout"
          onClick={() => {
            setServerUrl(apiBase());
            setShowSettings((v) => !v);
          }}
          title="Server address"
          aria-label="Server address"
        >
          ⚙️
        </button>
        </header>
        {settingsCard}
        <form className="login-card" onSubmit={(event) => void handleLogin(event)}>
          <h2>Dukan ka login</h2>
          <p className="login-hint">Username aur password dalen. Sirf isi dukan ka khata khulega.</p>
          <input
            value={shopUser}
            onChange={(event) => setShopUser(event.target.value)}
            placeholder="Username"
            autoComplete="username"
            autoCapitalize="none"
            aria-label="Username"
          />
          <input
            value={shopPass}
            onChange={(event) => setShopPass(event.target.value)}
            type="password"
            placeholder="Password"
            autoComplete="current-password"
            aria-label="Password"
          />
          {loginError && <p className="login-error">{loginError}</p>}
          <button type="submit" className="btn" disabled={loginBusy || !shopUser.trim() || !shopPass}>
            {loginBusy ? "Login ho raha hai…" : "Login karen"}
          </button>
        </form>
        <p className="footnote">BolKhata AI · har entry pehle confirm hoti hai</p>
      </main>
    );
  }

  return (
    <main className="app">
      <header className="topbar">
        <div className="brand">
          <div className="logo" aria-hidden="true">
            📒
          </div>
          <div style={{ minWidth: 0 }}>
            <h1 className="shop-name">{summary?.shop_name ?? "BolKhata AI"}</h1>
            <p className="shop-sub urdu">بول کھاتہ — آواز سے کھاتہ</p>
          </div>
        </div>
        <div className="top-actions">
          <button
            type="button"
            className="logout"
            onClick={() => {
              setServerUrl(apiBase());
              setShowSettings((v) => !v);
            }}
            title="Server address"
            aria-label="Server address"
          >
            ⚙️
          </button>
          <button
            type="button"
            className="logout"
            onClick={() => {
              const next = !speaker;
              setSpeaker(next);
              setSpeechEnabled(next);
              if (next) speak("Awaz on ho gayi.");
            }}
            title={speaker ? "Awaz band karen" : "Awaz on karen"}
            aria-label={speaker ? "Awaz band karen" : "Awaz on karen"}
          >
            {speaker ? "🔈" : "🔇"}
          </button>
          <span className={`status-dot${online ? "" : " off"}`} title={online ? "Online" : "Offline"} />
          <button
            type="button"
            className="logout"
            onClick={() => {
              api.logout();
              setAuthed(false);
              setSummary(null);
              setCustomers([]);
            }}
            title="Logout"
            aria-label="Logout"
          >
            🔒
          </button>
        </div>
      </header>

      <section className="cards" aria-label="Aaj ka khulasa">
        <div className="card red">
          <p className="card-label">▲ Total Udhaar Lena Hai</p>
          <p className="card-value">{formatPKR(totalUdhaar)}</p>
          <p className="card-note">{dueCount} customers se lena hai</p>
        </div>
        <div className="card green">
          <p className="card-label">▼ Aaj Ki Wasooli</p>
          <p className="card-value">{formatPKR(todayCollected)}</p>
          <p className="card-note">
            Aaj udhaar: {formatPKR(summary?.today_udhaar_pkr ?? 0)}
          </p>
        </div>
      </section>

      {settingsCard}

      <MicButton onAudio={handleAudio} onError={(message) => notify({ message, kind: "error" })} />

      <button type="button" className="text-toggle" onClick={() => setShowText((v) => !v)}>
        {showText ? "▲ Text band karen" : "⌨️ Voice kaam nahi kar rahi? Text mein likhen"}
      </button>

      {showText && (
        <div className="text-box">
          <textarea
            value={text}
            onChange={(event) => setText(event.target.value)}
            placeholder='Misal: "Ali bhai ke naam dedh hazar rupay 5 kilo chawal likh lo"'
            aria-label="Transcript"
          />
          <div className="chips">
            {SAMPLE_PHRASES.map((phrase) => (
              <button key={phrase} type="button" className="chip" onClick={() => setText(phrase)}>
                {phrase.length > 34 ? `${phrase.slice(0, 34)}…` : phrase}
              </button>
            ))}
          </div>
          <button
            type="button"
            className="btn"
            disabled={!text.trim()}
            onClick={() => void handleTextSubmit(text)}
          >
            Check karen
          </button>
        </div>
      )}

      <div className="section-title">
        <h2>Customers</h2>
        <span>{summary?.customers_count ?? visibleCustomers.length} total</span>
      </div>

      <div className="search">
        <input
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder="Naam se dhunden…"
          inputMode="search"
          aria-label="Search customer"
        />
        <span className="search-icon" aria-hidden="true">
          🔍
        </span>
      </div>

      {loading ? (
        <p className="empty">Load ho raha hai…</p>
      ) : visibleCustomers.length === 0 ? (
        <p className="empty">
          {search ? "Is naam ka customer nahi mila." : "Abhi koi customer nahi. Mic dabaein aur pehla udhaar likhein."}
        </p>
      ) : (
        <div className="list">
          {visibleCustomers.map((customer) => {
            const due = customer.total_balance_pkr > 0;
            return (
              <div className="row" key={customer.id}>
                <div className="avatar" aria-hidden="true">
                  {customer.name.trim().charAt(0).toUpperCase()}
                </div>
                <button
                  type="button"
                  className="row-main row-btn"
                  onClick={() => setHistoryFor(customer)}
                  aria-label={`${customer.name} ka khata kholein`}
                >
                  <p className="row-name">{customer.name}</p>
                  <p className="row-sub">
                    {customer.phone_number ?? "phone nahi"}
                    {customer.last_transaction_at ? " · abhi" : ""}
                  </p>
                </button>
                <div className={`row-balance ${due ? "due" : "clear"}`}>
                  {due ? formatPKR(customer.total_balance_pkr) : "Clear"}
                </div>
                <button
                  type="button"
                  className="wa-btn"
                  onClick={() => void handleReminder(customer)}
                  disabled={!due}
                  aria-label={`WhatsApp reminder to ${customer.name}`}
                  title="WhatsApp reminder"
                >
                  💬
                </button>
              </div>
            );
          })}
        </div>
      )}

      {summary && summary.low_stock.length > 0 && (
        <section className="stock" aria-label="Low stock">
          <h3>⚠️ Stock khatam ho raha hai ({summary.low_stock_count})</h3>
          <ul>
            {summary.low_stock.map((item) => (
              <li key={item.id}>
                {item.item_name}: {Number(item.stock_quantity.toFixed(2))} {item.unit}
              </li>
            ))}
          </ul>
        </section>
      )}

      <details className="backup" open={showOpening} onToggle={(event) => setShowOpening((event.currentTarget as HTMLDetailsElement).open)}>
        <summary>📒 Purana khata (paper se)</summary>
        <div className="backup-body">
          <p className="backup-line">Nayi dukan hai? Apne kagzi khate ke baqaya yahan likhen. Har customer ki ek line: Naam, raqam. Phone chahen to teesra hissa bhi dalen.</p>
          <form className="opening-form" onSubmit={(event) => void handleOpeningImport(event)}>
            <textarea
              value={openingText}
              onChange={(event) => setOpeningText(event.target.value)}
              placeholder={"Ali Raza, 2500, 0321-1234567\nBilal Ahmed, 1800"}
              aria-label="Purane khate ke baqaya"
              rows={5}
            />
            <button type="submit" className="btn" disabled={openingBusy || !openingText.trim()}>
              {openingBusy ? "Load ho raha hai…" : "Purana khata load karen"}
            </button>
            <p className="backup-note">Yeh raqam mojooda balance mein jud jayegi. Pehle se mojood naam skip ho jayega.</p>
          </form>
        </div>
      </details>
      <details className="backup">
        <summary>💾 Backup</summary>
        <div className="backup-body">
          <p className="backup-line">Khata ki ek copy apne paas rakhen. File kisi bhi din wapas load ho sakti hai.</p>
          <button type="button" className="btn" onClick={() => void handleBackup()}>
            ⬇️ Backup download karen
          </button>
          <button type="button" className="btn ghost" onClick={() => void handleShareBackup()}>
            ↗️ Backup share karen
          </button>
          <label className="btn ghost file-btn">
            ⬆️ Backup load karen
            <input
              type="file"
              accept="application/json,.json"
              onChange={(event) => void handleRestore(event)}
              hidden
            />
          </label>
          <p className="backup-note">Load karne se mojooda khata is file se badal jayega.</p>
        </div>
      </details>

      <p className="footnote">BolKhata AI · har entry pehle confirm hoti hai</p>

      {reminderFor && (
        <ReminderModal reminder={reminderFor} onClose={() => setReminderFor(null)} />
      )}

      {historyFor && (
        <HistoryModal
          customerId={historyFor.id}
          customerName={historyFor.name}
          onClose={() => setHistoryFor(null)}
          onChanged={() => void load(search)}
        />
      )}

      {preview && (
        <ConfirmModal
          entry={preview}
          saving={saving}
          error={modalError}
          onConfirm={() => void handleConfirm()}
          onCancel={() => {
            setPreview(null);
            setModalError(null);
          }}
        />
      )}

      {toast && (
        <div className={`toast${toast.kind === "error" ? " error" : ""}`} role="status">
          {toast.message}
          {toast.detail && <small>{toast.detail}</small>}
        </div>
      )}
    </main>
  );
}
