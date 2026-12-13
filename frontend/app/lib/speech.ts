/**
 * Speaks a voice entry out loud in Roman Urdu, with the phone's own voice.
 * No API key and no download: the browser does the talking.
 *
 * The pure helpers (urduWords, spokenPreview, spokenSaved) do not touch the
 * browser, so they are easy to test on their own.
 */

const ON_KEY = "bolkhata_speaker";

const ONES = ["", "aik", "do", "teen", "chaar", "paanch", "chhe", "saat", "aath", "nau"];
const TEENS = [
  "das",
  "gyarah",
  "barah",
  "terah",
  "chaudah",
  "pandrah",
  "solah",
  "satrah",
  "atharah",
  "unnees",
];
const TENS = ["", "", "bees", "tees", "chalees", "pachas", "saath", "sattar", "assi", "nawway"];

// Urdu numbers 21-99 do not follow "tens + units" (25 is "pachees", not "bees paanch").
// Index by the tens digit, then by the unit (1-9).
const DECADES: string[][] = [
  [],
  [],
  ["ikees", "bais", "teis", "chaubees", "pachees", "chhabbees", "sattais", "atthais", "untees"],
  ["ikattis", "battis", "taintis", "chauntis", "paintis", "chhattis", "saintis", "adtis", "untalis"],
  ["iktalis", "bayalis", "taintalis", "chawalis", "paintalis", "chhiyalis", "saintalis", "adtalis", "unchas"],
  ["ikyawan", "bawan", "tirpan", "chawwan", "pachpan", "chhappan", "sattawan", "atthawan", "unsath"],
  ["iksath", "basath", "tirshath", "chausath", "painsath", "chhiyasath", "sarsath", "arsath", "unsattar"],
  ["ikhattar", "bahattar", "tihattar", "chauhattar", "pachattar", "chhihattar", "sathattar", "atthattar", "unhattar"],
  ["ikyasi", "bayasi", "tirasi", "chaurasi", "panchasi", "chhiyasi", "sattasi", "atthasi", "nuwasi"],
  ["ikyanwe", "banwe", "tiranwe", "chauranwe", "panchanwe", "chhiyanwe", "sattanwe", "atthanwe", "ninyanwe"],
];

export type SpokenEntry = {
  intent: string;
  customer_name: string | null;
  amount_pkr: number;
};

function belowHundred(n: number): string {
  if (n <= 0) return "";
  if (n < 10) return ONES[n];
  if (n < 20) return TEENS[n - 10];
  const tens = Math.floor(n / 10);
  const units = n % 10;
  if (!units) return TENS[tens];
  return DECADES[tens]?.[units - 1] ?? `${TENS[tens]} ${ONES[units]}`;
}

/** 525 -> "paanch sau pachees". Large numbers fall back to digits. */
export function urduWords(amount: number): string {
  const n = Math.round(Number(amount) || 0);
  if (n <= 0) return "sifar";
  if (n >= 100000) return String(n);

  const parts: string[] = [];
  const thousands = Math.floor(n / 1000);
  const rest = n % 1000;
  if (thousands) parts.push(`${belowHundred(thousands)} hazar`);
  const hundreds = Math.floor(rest / 100);
  if (hundreds) parts.push(`${ONES[hundreds]} sau`);
  const tail = rest % 100;
  if (tail) parts.push(belowHundred(tail));
  return parts.join(" ").replace(/\s+/g, " ").trim();
}

function shortName(name: string | null): string {
  return (name ?? "").trim().split(/\s+/)[0] || "customer";
}

/** What the app says before the shopkeeper taps "Theek Hai". */
export function spokenPreview(entry: SpokenEntry): string {
  if (entry.intent === "UNKNOWN") return "Baat samajh nahi aayi. Dobara bolen.";
  const name = shortName(entry.customer_name);
  const money = urduWords(entry.amount_pkr);
  if (entry.intent === "CHECK_BALANCE") return `${name} ka baqaya ${money} rupay.`;
  const kind = entry.intent === "RECORD_PAYMENT" ? "wasooli" : "udhaar";
  return `${name} ka ${money} rupay ${kind}. Theek hai?`;
}

/** What the app says after the entry is saved. */
export function spokenSaved(entry: SpokenEntry): string {
  if (entry.intent !== "ADD_UDHAAR" && entry.intent !== "RECORD_PAYMENT") return "";
  const name = shortName(entry.customer_name);
  const money = urduWords(entry.amount_pkr);
  const kind = entry.intent === "RECORD_PAYMENT" ? "wasooli likh di" : "udhaar likh diya";
  return `${name} ka ${money} rupay ${kind}.`;
}

// --------------------------------------------------------------------------- //
// The talking part
// --------------------------------------------------------------------------- //

export function speechSupported(): boolean {
  return typeof window !== "undefined" && "speechSynthesis" in window;
}

export function speechEnabled(): boolean {
  if (typeof window === "undefined") return false;
  return window.localStorage.getItem(ON_KEY) !== "off";
}

export function setSpeechEnabled(on: boolean): void {
  if (typeof window === "undefined") return;
  window.localStorage.setItem(ON_KEY, on ? "on" : "off");
  if (!on && speechSupported()) window.speechSynthesis.cancel();
}

let cachedVoice: SpeechSynthesisVoice | null = null;

// Voice lists load asynchronously in most browsers; refresh the choice when they do.
if (typeof window !== "undefined" && "speechSynthesis" in window) {
  try {
    window.speechSynthesis.addEventListener("voiceschanged", () => {
      cachedVoice = pickVoice();
    });
  } catch {
    /* older browsers have no addEventListener here */
  }
}

function pickVoice(): SpeechSynthesisVoice | null {
  const voices = window.speechSynthesis.getVoices();
  if (!voices.length) return null;
  for (const prefix of ["ur", "hi", "en-in", "en-pk"]) {
    const hit = voices.find((voice) => (voice.lang ?? "").toLowerCase().startsWith(prefix));
    if (hit) return hit;
  }
  return voices.find((voice) => voice.default) ?? voices[0] ?? null;
}

/** Say one line. Silence (or an unsupported browser) is never an error. */
export function speak(text: string): void {
  if (!text || !speechSupported() || !speechEnabled()) return;
  try {
    const synth = window.speechSynthesis;
    synth.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    const voice = cachedVoice ?? pickVoice();
    cachedVoice = voice;
    if (voice) {
      utter.voice = voice;
      utter.lang = voice.lang;
    } else {
      utter.lang = "ur-PK"; // let the system pick; it updates when voices load
    }
    utter.rate = 0.95;
    utter.pitch = 1;
    synth.speak(utter);
  } catch {
    /* speaking is a bonus; the screen still shows everything */
  }
}
