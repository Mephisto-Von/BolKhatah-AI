/**
 * Typed client for the BolKhata FastAPI backend.
 */
const DEFAULT_API_BASE =
  process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8000";
const API_BASE_KEY = "bolkhata_api_base";

export function normalizeApiBase(raw: string): string {
  const trimmed = raw.trim().replace(/\/+$/, "");
  if (!trimmed) return "";
  if (/^https?:\/\//i.test(trimmed)) return trimmed;
  return `http://${trimmed}`;
}

export function apiBase(): string {
  if (typeof window === "undefined") return DEFAULT_API_BASE;
  const saved = window.localStorage.getItem(API_BASE_KEY);
  if (saved && saved.trim()) return normalizeApiBase(saved) || DEFAULT_API_BASE;
  return DEFAULT_API_BASE;
}

export function setApiBase(url: string): string {
  const clean = normalizeApiBase(url);
  if (typeof window === "undefined") return clean;
  if (clean) window.localStorage.setItem(API_BASE_KEY, clean);
  else window.localStorage.removeItem(API_BASE_KEY);
  return clean;
}

export function resetApiBase(): void {
  if (typeof window !== "undefined") window.localStorage.removeItem(API_BASE_KEY);
}

export const API_BASE = DEFAULT_API_BASE;

const TOKEN_KEY = "bolkhata_token";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string): void {
  if (typeof window !== "undefined") window.localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken(): void {
  if (typeof window !== "undefined") window.localStorage.removeItem(TOKEN_KEY);
}

export type ShopLogin = {
  access_token: string;
  token_type: string;
  shopkeeper_id: number;
  shop_name: string;
  username: string;
};

export type Item = { name: string; quantity: number; unit: string };

export type Intent = "ADD_UDHAAR" | "RECORD_PAYMENT" | "CHECK_BALANCE" | "UNKNOWN";

export type StockChange = {
  item_name: string;
  unit: string;
  deducted: number;
  restored: number;
  stock_after: number | null;
  matched: boolean;
};

export type VoiceEntry = {
  transcript: string;
  stt_provider: string;
  parser: string;
  intent: Intent;
  customer_id: number | null;
  customer_name: string | null;
  customer_is_new: boolean;
  amount_pkr: number;
  items: Item[];
  confirmation_message_urdu: string;
  confidence_score: number;
  current_balance_pkr: number | null;
  new_balance_pkr: number | null;
  committed: boolean;
  transaction_id: number | null;
  stock_changes: StockChange[];
  warnings: string[];
};

export type Customer = {
  id: number;
  name: string;
  phone_number: string | null;
  total_balance_pkr: number;
  last_transaction_at: string | null;
};

export type LowStock = {
  id: number;
  item_name: string;
  unit: string;
  stock_quantity: number;
  low_stock_threshold: number;
};

export type Summary = {
  shop_name: string;
  total_receivable_pkr: number;
  today_collected_pkr: number;
  today_udhaar_pkr: number;
  customers_count: number;
  udhaar_customers_count: number;
  low_stock: LowStock[];
  low_stock_count: number;
};

export type TxType = "UDHAAR_GIVEN" | "PAYMENT_RECEIVED";

export type TransactionRow = {
  id: number;
  type: TxType;
  amount_pkr: number;
  items_summary: string | null;
  items: Item[];
  raw_transcript: string | null;
  confidence_score: number;
  created_at: string;
};

export type CustomerHistory = {
  customer_id: number;
  customer_name: string;
  balance_pkr: number;
  transactions: TransactionRow[];
};

export type TransactionChange = {
  transaction: TransactionRow | null;
  customer_id: number;
  customer_name: string;
  deleted: boolean;
  balance_pkr: number;
  stock_changes: StockChange[];
};

export type RestoreResult = {
  shop_name: string;
  customers: number;
  transactions: number;
  inventory: number;
  balances_recalculated: boolean;
};

export type OpeningImportResult = {
  shop_name: string;
  customers_added: number;
  total_receivable_pkr: number;
  skipped: string[];
};

export type Reminder = {
  customer_id: number;
  customer_name: string;
  balance_pkr: number;
  phone_number: string | null;
  has_phone: boolean;
  whatsapp_url: string;
  message: string;
};

export class ApiError extends Error {
  code: string;
  status: number;
  constructor(message: string, status: number, code = "error") {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function readError(res: Response): Promise<ApiError> {
  let message = `Server error (${res.status})`;
  let code = "error";
  try {
    const body = await res.json();
    if (typeof body?.detail === "string") message = body.detail;
    else if (Array.isArray(body?.detail) && body.detail[0]?.msg) message = body.detail[0].msg;
    if (typeof body?.code === "string") code = body.code;
  } catch {
    /* non-JSON error body */
  }
  return new ApiError(message, res.status, code);
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let res: Response;
  try {
    const base = apiBase();
    res = await fetch(`${base}${path}`, { cache: "no-store", ...init, headers });
  } catch {
    throw new ApiError(
      `Server se rabta nahi hua. Backend chal raha hai? (${apiBase()})`,
      0,
      "network"
    );
  }
  if (res.status === 401) {
    clearToken();
    throw new ApiError("Login karen.", 401, "unauthorized");
  }
  if (!res.ok) throw await readError(res);
  return (await res.json()) as T;
}

export const api = {
  login: async (username: string, password: string) => {
    const body = await request<ShopLogin>("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
    setToken(body.access_token);
    return body;
  },

  logout: () => clearToken(),

  summary: () => request<Summary>("/api/dashboard-summary"),

  customers: (search = "") =>
    request<Customer[]>(
      `/api/customers${search.trim() ? `?search=${encodeURIComponent(search.trim())}` : ""}`
    ),

  voiceEntry: (blob: Blob, filename: string) => {
    const form = new FormData();
    form.append("audio", blob, filename);
    form.append("commit", "false");
    // Do not set Content-Type: the browser adds the multipart boundary.
    return request<VoiceEntry>("/api/voice-entry", { method: "POST", body: form });
  },

  voiceEntryText: (transcript: string) =>
    request<VoiceEntry>("/api/voice-entry-text", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ transcript, commit: false }),
    }),

  commit: (entry: VoiceEntry) =>
    request<VoiceEntry>("/api/voice-entry/commit", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        intent: entry.intent,
        customer_name: entry.customer_name ?? "",
        amount_pkr: entry.amount_pkr,
        items: entry.items,
        raw_transcript: entry.transcript,
        confidence_score: entry.confidence_score,
        confirmation_message_urdu: entry.confirmation_message_urdu,
      }),
    }),

  reminder: (customerId: number) =>
    request<Reminder>(`/api/send-reminder/${customerId}`, { method: "POST" }),

  history: (customerId: number) =>
    request<CustomerHistory>(`/api/customers/${customerId}/transactions`),

  editTransaction: (id: number, patch: Partial<Pick<TransactionRow, "type" | "amount_pkr" | "items_summary" | "items">>) =>
    request<TransactionChange>(`/api/transactions/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    }),

  deleteTransaction: (id: number) =>
    request<TransactionChange>(`/api/transactions/${id}`, { method: "DELETE" }),

  openingCustomers: (customers: { name: string; phone_number?: string | null; opening_balance_pkr: number }[]) =>
    request<OpeningImportResult>("/api/opening-customers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ customers }),
    }),

  backup: () => request<Record<string, unknown>>("/api/backup"),

  restore: (payload: unknown) =>
    request<RestoreResult>("/api/restore", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
};

export function formatPKR(amount: number): string {
  return `Rs ${Math.round(amount).toLocaleString("en-PK")}`;
}

export function intentLabel(intent: Intent): string {
  switch (intent) {
    case "ADD_UDHAAR":
      return "Udhaar diya";
    case "RECORD_PAYMENT":
      return "Wasooli hui";
    case "CHECK_BALANCE":
      return "Khata check";
    default:
      return "Samajh nahi aaya";
  }
}

export function formatItems(items: Item[]): string {
  return items.map((i) => `${Number(i.quantity.toFixed(2))} ${i.unit} ${i.name}`).join(", ");
}
