# BolKhata AI — بول کھاتہ

Voice-first *udhaar khata* and inventory assistant for Pakistani karyana stores and
wholesale merchants. The shopkeeper holds the microphone button and speaks in Urdu or
Roman-Urdu:

> "Ali bhai ke naam 1500 rupay 5 kilo chawal likh lo"
> "Usman ne 800 rupay jama karwa diye"

The app transcribes the voice, extracts the customer, the amount and the goods, and
shows a **confirm** screen. Nothing is saved until the shopkeeper taps **Theek Hai**.

---

## What is inside

```
.
├── backend/                  FastAPI + SQLAlchemy backend
│   ├── app/
│   │   ├── main.py           REST endpoints
│   │   ├── models.py         Shopkeeper, Customer, Transaction, InventoryItem
│   │   ├── schemas.py        request / response models
│   │   ├── ai_pipeline.py    Whisper STT + LLM JSON extraction (with fallback)
│   │   ├── nlp_offline.py    rule-based Urdu/Roman-Urdu parser (no API key needed)
│   │   ├── ledger.py         balance maths, stock deduction, dashboard, reminders
│   │   ├── db.py             engine + session
│   │   ├── config.py         settings from .env
│   │   └── seed.py           demo shop, 6 customers, 8 inventory items
│   ├── tests/test_nlp.py     parser tests (the 5 karyana transcripts + more)
│   ├── tests/test_bolkhata.py QA suite: 15 messy transcripts, ledger integrity,
│   │                         concurrency, mocked Whisper/LLM, live-mode tests
│   ├── pytest.ini
│   ├── requirements.txt
│   └── .env.example
├── mobile/                   Capacitor shells -> Android APK / iOS app (see MOBILE.md)
│   ├── android/              Android Studio project
│   ├── ios/                  Xcode project
│   └── capacitor.config.ts
├── QA-CHECKLIST.md           manual field-testing checklist
└── frontend/                 Next.js 15 PWA (mobile first, thumb friendly)
    ├── app/page.tsx          home screen: cards, mic, customers
    ├── app/components/       MicButton (hold to speak), ConfirmModal
    ├── app/lib/api.ts        typed API client, PKR formatting
    ├── public/manifest.webmanifest, sw.js
    └── .env.local.example
```

### The AI pipeline

1. **Speech to text** — Whisper `whisper-1` (OpenAI) or `whisper-large-v3` (Groq),
   with `language="ur"` and a karyana-store prompt to bias the vocabulary.
2. **Intent + entities** — `gpt-4o-mini` (OpenAI, strict JSON schema) or
   `gemini-2.0-flash` (Gemini, `responseSchema`). Returns
   `intent`, `customer_name`, `amount_pkr`, `items[]`, `confirmation_message_urdu`,
   `confidence_score`.
3. **Fallback** — if no key is set, the STT or the LLM call fails, or the shop is
   offline, `nlp_offline.py` parses the transcript with rules. The response says
   which path was used (`parser`: `openai` | `gemini` | `offline-rules`).
   This is why the demo works with **zero API keys**.

Spoken numbers are handled: `dedh hazar` = 1500, `dhai sau` = 250, `sawa hazar` = 1250,
`paune do hazar` = 1750, `ek hazar paanch sau` = 1500, `1.5k` = 1500.

---

## Run it locally

Requirements: **Python 3.11+**, **Node.js 18+**.

### 1. Backend (terminal 1)

```bash
cd backend

# Windows (Git Bash)
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
cp .env.example .env            # optional: add OPENAI_API_KEY or GROQ_API_KEY
.venv/Scripts/python.exe -m app.seed
.venv/Scripts/python.exe -m uvicorn app.main:app --reload --port 8000
```

```bash
# macOS / Linux
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m app.seed
uvicorn app.main:app --reload --port 8000
```

Check it: <http://127.0.0.1:8000/api/health> — interactive docs at
<http://127.0.0.1:8000/docs>.

`python -m app.seed` is safe to re-run: it skips if the demo shop already exists.
It prints the first shop login once, as `Login ready -> username: shop   password: ...`.
If `SHOP_PASSWORD` is empty in `backend/.env`, that printed password is random.
Set `SHOP_PASSWORD` in `backend/.env` before you run the seed if you want a password you choose.

### 2. Frontend (terminal 2)

```bash
cd frontend
npm install
cp .env.local.example .env.local
npm run dev
```

Open <http://127.0.0.1:3000> on the phone or on the desktop browser.
To install it as an app, run `npm run build && npm start` and open the URL on the
phone; the browser then offers **Add to Home screen** (service worker is
production-only).

### 3. Tests

```bash
cd backend
.venv/Scripts/python.exe -m pytest -q      # Windows
.venv/bin/python -m pytest -q            # macOS / Linux
```

Expected: **122 passed, 2 skipped** (the 2 skipped tests are the opt-in live ones).

What runs:

- `tests/test_nlp.py` — the 5 brief transcripts, Urdu script, spoken numbers, noise.
- `tests/test_bolkhata.py` — the QA suite:
  - 15 realistic messy karyana transcripts (`dedh hazar`, `sawa paanch sau` = 525,
    `paunay do hazar` = 1,750, `pachaas`, code-switched English, Urdu script).
  - 16 spoken-number cases and a direct `read_number()` check.
  - Missing amount, missing name, empty audio, traffic noise → `UNKNOWN` and **no**
    ledger change.
  - Fuzzy names: `Ali Bhai` / `Ali sahab` / `Ali` → one profile; two saved `Ali`s →
    the parser refuses to guess.
  - Ledger: udhaar up + stock down, partial payment, advance credit (negative), zero
    amounts, unknown inventory item, preview writes nothing, 2-decimal rounding.
  - Concurrency: 10 sockets adding 100 PKR at the same moment, and 5 payments at once.
  - Dashboard totals, low stock, and the Pakistan-midnight day boundary.
  - API: mocked Whisper + mocked LLM, LLM 500 → rules fallback, missing STT key → 503,
    bad file type → 415, empty transcript → 422, preview → confirm → save once.

### Live AI tests (opt-in)

These two tests call the real providers. They are **skipped** unless you ask for them,
so the normal run never spends money and never needs the network.

```bash
cd backend

# 1. Real LLM only (needs one key in backend/.env)
BOLKHATA_LIVE=1 .venv/Scripts/python.exe -m pytest tests/test_bolkhata.py -k live -v

# 2. Real speech-to-text + LLM, with your own recording
BOLKHATA_LIVE=1 BOLKHATA_LIVE_AUDIO=/path/to/voice.m4a \
  .venv/Scripts/python.exe -m pytest tests/test_bolkhata.py -k live -v
```

| Test | What it proves |
| --- | --- |
| `test_live_llm_extraction` | The real model is reached (`parser` is not `offline-rules`) and turns "Ali bhai ke naam sawa paanch sau rupay 2 kilo cheeni likh do" into ADD_UDHAAR, Ali, **525**, 2 kg Cheeni |
| `test_live_speech_to_text` | The real Whisper endpoint accepts your audio file and returns a non-empty transcript (`stt_provider` = `groq` or `openai`) |

What happens in each case:

- **No `BOLKHATA_LIVE=1`** → both tests are skipped: `122 passed, 2 skipped`.
- **`BOLKHATA_LIVE=1` but no key** → the LLM test fails with "live LLM was not reached".
- **`BOLKHATA_LIVE=1` without `BOLKHATA_LIVE_AUDIO`** → the speech test is skipped.
- The ordinary tests clear the keys on purpose (an autouse fixture), so a key in
  `.env` can never make the normal suite call the network.
- Windows paths with spaces work: `BOLKHATA_LIVE_AUDIO="C:/Users/My Name/voice.m4a"`.
- Audio can be `.m4a`, `.mp3`, `.wav`, `.ogg` or `.webm`, up to 15 MB.
- A Groq key alone runs both tests: Whisper for speech, `openai/gpt-oss-120b` for parsing.

Status on this machine: the Groq key is set and both live tests pass. The speech test
was run with a synthetic voice, so **a real shopkeeper recording is still needed**.

Manual field testing (phone, voice, WhatsApp, APK): see `QA-CHECKLIST.md`.

---

## Environment variables

`backend/.env` (see `backend/.env.example`):

| Variable | Default | Meaning |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite:///./bolkhata.db` | SQLite for the prototype. Postgres: `postgresql+psycopg2://user:pass@localhost:5432/bolkhata` |
| `STT_PROVIDER` | `auto` | `auto` \| `openai` \| `groq` |
| `LLM_PROVIDER` | `auto` | `auto` \| `openai` \| `gemini` \| `groq` \| `offline` |
| `AUTH_SECRET` | empty | Signs the login tokens. Empty = random per start, so a restart logs everyone out |
| `TOKEN_TTL_HOURS` | `168` | How long a login lasts (7 days) |
| `SHOP_USERNAME`, `SHOP_PASSWORD` | `shop`, empty | The login that `python -m app.seed` creates |
| `OPENAI_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY` | empty | Leave empty to run on the rule-based parser |
| `CORS_ORIGINS` | `http://localhost:3000,...` | Allowed frontend origins |
| `MAX_UPLOAD_MB` | `15` | Voice note size limit |

`frontend/.env.local`: `NEXT_PUBLIC_API_BASE` (default `http://127.0.0.1:8000`).
The web app asks for the shop username and password, then keeps the token in
`localStorage`. The APK does the same, so the phone needs one login.

> Note: the browser microphone needs a secure context. `http://127.0.0.1` and
> `http://localhost` count as secure. On a real phone use HTTPS or a tunnel
> (`npx localtunnel --port 3000`), and point `NEXT_PUBLIC_API_BASE` at the tunnelled
> backend URL too.

---

## API

| Method | Path | Purpose |
| --- | --- | --- |
Every route except `/api/health` and `/api/login` needs `Authorization: Bearer <token>`.
The token names the shop, so no route takes a `shopkeeper_id` any more. A 401 means
"login again".

### Two shops on one Wi-Fi

Each shop has its own username and password. The token carries the shop id, and every
query is filtered by it, so one shop cannot read or change another shop's khata.

```bash
cd backend
# make a second account (random password if you leave --password out)
python -m app.seed --new-shop "Bilal Kiryana Store" --phone 0300-7778889 --username bilal
```

The id in a URL (`/api/customers/7/transactions`, `/api/transactions/42`) is checked
against the logged-in shop. A customer or entry that belongs to another shop answers
**404**, not a hint that it exists. This is covered by
`test_a_second_shop_sees_only_its_own_khata`.

There is no default shop anywhere: `ledger.get_shop()` and `dashboard_metrics()`
require the id, and only the login token supplies it. Shop 1 exists only because
`python -m app.seed` created it.

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Status + which STT/LLM path is active (open) |
| `POST` | `/api/login` | `{username, password}` -> bearer token (open) |
| `POST` | `/api/voice-entry` | Audio upload (`file` field `audio`, plus `commit`). `commit=false` = preview, `commit=true` = saves immediately |
| `POST` | `/api/voice-entry-text` | Same pipeline from text (demo box, tests) |
| `POST` | `/api/voice-entry/commit` | Saves a preview after **Theek Hai** |
| `POST` | `/api/opening-customers` | Enter paper-khata opening balances for a new shop. Login required. No entry rows are made; a name that already exists is skipped |
| `GET` | `/api/customers?search=ali` | Customers, highest pending udhaar first |
| `GET` | `/api/customers/{id}/transactions` | That customer's saved entries, newest first, with the balance |
| `PATCH` | `/api/transactions/{id}` | Fix an entry (`type`, `amount_pkr`, `items` or `items_summary`). Balance moves by the difference and stock is re-matched to the corrected goods |
| `DELETE` | `/api/transactions/{id}` | Remove an entry, take its amount out of the balance, and put its goods back into stock |
| `GET` | `/api/backup` | Download the whole khata as one JSON file (`attachment`) |
| `POST` | `/api/restore` | Load such a file back. It **replaces** this shop's khata |
| `GET` | `/api/dashboard-summary` | Total receivable, today's cash, today's udhaar, low stock |
| `GET` | `/api/inventory` | Stock levels and low-stock flags |
| `POST` | `/api/send-reminder/{customer_id}` | WhatsApp click-to-chat URL with a Roman-Urdu reminder |

### Example

```bash
# 1. Login (the shop account made by `python -m app.seed`)
# Use the password printed by the seed, or the SHOP_PASSWORD you set in backend/.env.
# There is no fixed demo password in a fresh clone.
SHOP_PASSWORD_INPUT='your-shop-password'
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/api/login \
  -H "Content-Type: application/json" \
  -d "{\"username\":\"shop\",\"password\":\"$SHOP_PASSWORD_INPUT\"}" \
  | python -c "import json,sys; print(json.load(sys.stdin)['access_token'])")

# 2. Text to ledger
curl -X POST http://127.0.0.1:8000/api/voice-entry-text \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"transcript":"Ali bhai ke naam dedh hazar rupay 5 kilo chawal likh lo"}'

# 3. Voice note
curl -X POST http://127.0.0.1:8000/api/voice-entry \
  -H "Authorization: Bearer $TOKEN" \
  -F "audio=@voice.m4a" -F "commit=false"

# 4. Reminder link
curl -X POST -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/api/send-reminder/1

# 5. Paper-khata opening balances (login required, existing names are skipped)
curl -X POST http://127.0.0.1:8000/api/opening-customers \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"customers":[{"name":"Old Customer","opening_balance_pkr":2500,"phone_number":"0321-111"}]}'
```

Each response has this shape:

```json
{
  "transcript": "Ali bhai ke naam 1500 rupay 5 kilo chawal ke likh lo",
  "stt_provider": "groq",
  "parser": "openai",
  "intent": "ADD_UDHAAR",
  "customer_id": 1,
  "customer_name": "Ali Raza",
  "customer_is_new": false,
  "amount_pkr": 1500.0,
  "items": [{ "name": "Chawal", "quantity": 5, "unit": "kg" }],
  "confirmation_message_urdu": "Ali Raza ke khate mein 1,500 PKR (5 kg Chawal) udhaar darj kar diye gaye hain. Ab total baqaya 4,950 PKR hai.",
  "confidence_score": 0.95,
  "current_balance_pkr": 3450.0,
  "new_balance_pkr": 4950.0,
  "committed": false,
  "transaction_id": null,
  "stock_changes": [],
  "warnings": []
}
```

---

Editing and deleting are balance-safe: the balance moves by `new − old` (edit) or
`−old` (delete) inside one `UPDATE ... balance = balance + delta`, so two phones
cannot lose a change. The balance is only moved by the difference, so the rest of
the customer's history stays correct.

Stock follows the ledger: it is cut when goods go out on credit, put back when that
entry is deleted or edited to a payment, and cut again for the corrected goods.
Payments never move stock. Each udhaar entry keeps its goods as structured items
(`items_json`); entries saved before that field existed are read back from their
"5 kg Chawal" text.

## WhatsApp reminder

`POST /api/send-reminder/{customer_id}` returns a **click-to-chat link**, not a sent
message:

```
https://wa.me/923211234567?text=<Roman-Urdu line + Urdu-script line>
```

The text carries the customer's name, the shop name and the real balance, for example:

```
Assalam-o-Alaikum Ali bhai! Al-Madina Karyana Store ki taraf se yaad dehani:
aap ke khate par Rs 3,450 udhaar baqi hai. Bara-e-karam waqt par ada kar dein. Shukriya!

اسلام علیکم! آپ کے کھاتے پر 3,450 روپے ادھار باقی ہے۔ براہ کرم وقت پر ادا کریں۔ شکریہ!
```

Phone `0321-1234567` becomes `923211234567` for the link. A customer with no phone
gets `https://wa.me/?text=...`, and WhatsApp asks the shopkeeper to pick a contact.

In the app, the 💬 button on a customer opens a preview sheet with the message, the
phone number and a **WhatsApp kholein** button. Nothing is sent by the app: WhatsApp
opens with the text filled in, and the shopkeeper presses Send.

## Spoken confirmation

The app says the entry out loud in Roman Urdu, so the shopkeeper can check it with
both hands busy:

- before saving: "Ali ka paanch sau rupay udhaar. Theek hai?"
- after saving: "Ali ka paanch sau rupay udhaar likh diya."

The voice comes from the phone (`speechSynthesis`): no key, no audio download. It
uses an Urdu voice when the phone has one, then Hindi, then English. The 🔈 button in
the header turns it off and on, and the choice is remembered on that phone.

Numbers are spoken the Urdu way (`525` -> "paanch sau pachees"). The word lists live
in `frontend/app/lib/speech.ts` and can be checked without a browser:

```bash
cp frontend/app/lib/speech.ts /tmp/speech.ts
node --experimental-strip-types /tmp/check-speech.ts
```

## Paper khata onboarding (opening balances)

A new shop can start from its paper khata instead of an empty list. Log in first.
Then open **📒 Purana khata (paper se)** in the app.
Write one customer per line as `Name, amount`. Add a phone number only if you want one:

```text
Ali Raza, 2500, 0321-1234567
Bilal Ahmed, 1800
```

Tap **Purana khata load karen**. The app calls `POST /api/opening-customers` with
`OPENING` rows shaped like backup customers:

```json
{
  "customers": [
    {"name": "Ali Raza", "opening_balance_pkr": 2500, "phone_number": "0321-1234567"},
    {"name": "Bilal Ahmed", "opening_balance_pkr": 1800}
  ]
}
```

The route reuses the backup field `opening_balance_pkr`. It needs no new column.
Each row makes a customer whose balance is that amount. It makes no transaction
rows and it does not change stock. A name that already exists in this shop is
skipped and listed in `skipped`. It is not updated and not duplicated.
The reply has `shop_name`, `customers_added`, `total_receivable_pkr`, and `skipped`.

A later backup exports the same paper part again as `opening_balance_pkr`.
A restore keeps it with zero entries behind it.
Covered by `test_opening_import_puts_paper_balances_on_a_new_shop`.

## Backup and restore

`GET /api/backup` returns one JSON file: the shop, every customer, every entry,
the inventory, and an `opening_balance_pkr` per customer. That last number holds a
balance that has no entry behind it (a balance carried over from a paper khata).
The file has no passwords and no API keys.

`POST /api/restore` loads a file back into the logged-in shop and **replaces** the
current customers, entries and inventory in one transaction. Balances are rebuilt as
`opening balance + sum of entries`, so a hand-edited file cannot leave a balance that
its entries do not support. A file with the wrong `format` or `version` is refused
with 422 and changes nothing.

In the web app: open **💾 Backup**, then "Backup download karen" or "Backup load
karen". Keep the JSON file on a phone, a USB stick or a cloud drive.

### From the command line (works when the API will not start)

```bash
cd backend

# Save the whole khata to a file
.venv/Scripts/python.exe -m app.backup_cli export khata-backup.json

# Load it back. Asks first; --yes skips the question
.venv/Scripts/python.exe -m app.backup_cli import khata-backup.json --yes
```

It reads `DATABASE_URL` from `backend/.env`, so you can point it at a copy of the
database. `import` replaces that shop's customers, entries and inventory, and the
file is refused if it is not a BolKhata backup. This is the recovery path for a
broken laptop: copy `bolkhata.db` and the JSON file to a new machine, then import.

The file has `customers`, `transactions` (inside each customer) and `inventory`.
Tested by `test_cli_exports_wipes_and_restores_a_database`: export, delete every row,
import, and compare the totals.

### Daily automatic copy of the whole database

The server writes a full copy of `bolkhata.db` into `backend/backups/` once a day.
It checks every 10 minutes and makes a copy when the newest one is 24 hours old.
It also makes the first copy at the first start. The newest 14 copies are kept.
The copy uses SQLite's own backup call, so it is safe while the server runs.
Settings in `backend/.env` (all optional):

| Name | Default | Meaning |
| --- | --- | --- |
| `BACKUP_ENABLED` | `true` | Set to `false` to turn the daily copy off |
| `BACKUP_DIR` | `backups` next to the database | Where copies go. Use a USB disk or a synced folder to survive a disk failure |
| `BACKUP_INTERVAL_HOURS` | `24` | Hours between copies. `0` turns it off |
| `BACKUP_KEEP` | `14` | Number of copies to keep |

A copy on the same disk does not survive a dead disk. Point `BACKUP_DIR` at a
second disk, a USB drive or a synced folder for that.

```bash
cd backend

# Save a copy now
.venv/Scripts/python.exe -m app.backup_cli snapshot

# Show the copies, newest first
.venv/Scripts/python.exe -m app.backup_cli list

# Stop the server first (Ctrl+C), then put the newest copy back
.venv/Scripts/python.exe -m app.backup_cli restore

# Or put one chosen copy back
.venv/Scripts/python.exe -m app.backup_cli restore backups/bolkhata-2026-12-14_030000.db
```

`restore` refuses while the API answers on port 8000, refuses a file that is not
a BolKhata database, and saves the old database as
`bolkhata-before-restore-<stamp>.db` before it writes. A wrong choice can then be
undone by restoring that file. Start the server again after the restore.
Tested by `test_daily_backup_saves_a_full_copy_and_keeps_the_newest`,
`test_daily_backup_runs_once_a_day_not_on_every_check`,
`test_restore_puts_the_saved_database_back_and_keeps_a_safety_copy`,
`test_restore_refuses_while_server_runs_and_refuses_a_wrong_file` and
`test_cli_snapshot_list_and_restore`.

## Ledger rules

- `ADD_UDHAAR` adds the amount to the customer balance and reduces stock for each
  matched item. `RECORD_PAYMENT` subtracts it. A balance above zero means the
  customer owes the shop; negative means the shop holds an advance.
- Customers are matched case-insensitively, and loosely (`Ali` → `Ali Raza`).
  Unknown names create a new customer, flagged `customer_is_new`.
- Stock is only reduced for `ADD_UDHAAR`, and only for items that exist in
  `InventoryItem` (name match, then substring, then fuzzy). Unknown items are
  listed in the transaction text and reported with `matched: false`.
- Low stock = `stock_quantity <= low_stock_threshold`.
- Reminders normalise `0300-1234567` → `923001234567` for `wa.me`.

---

## The 5 test transcripts

`backend/tests/test_nlp.py` runs these against the parser:

| # | Transcript | Expected |
| --- | --- | --- |
| 1 | `Ali bhai ke naam 1500 rupay 5 kilo chawal ke likh lo` | ADD_UDHAAR · Ali · 1500 · 5 kg Chawal |
| 2 | `Usman ne 800 rupay jama karwa diye` | RECORD_PAYMENT · Usman · 800 |
| 3 | `Bilal ke naam dedh hazar rupay ka udhaar likh do, paanch kilo cheeni aur do liter tel` | ADD_UDHAAR · Bilal · 1500 · 5 kg Cheeni, 2 liter Tel |
| 4 | `dhai sau rupay Farhan se wasool ho gaye` | RECORD_PAYMENT · Farhan · 250 |
| 5 | `Ayesha bibi ke khate mein aath sau rupay likh do aur ek pack doodh` | ADD_UDHAAR · Ayesha Bibi · 800 · 1 pack Doodh |

Also covered: `Hamza ka kitna baqaya hai?` → CHECK_BALANCE, Urdu script input,
`sawa hazar`, `1.5k`, and a noisy transcript that must not crash.

Try them live in the UI: tap **"Voice kaam nahi kar rahi? Text mein likhen"** and use
the sample chips.

---

## Android and iOS apps

The same web app also ships as a native shell (Capacitor). The projects are already
in `mobile/android` and `mobile/ios`. Build steps, signing and the exact output paths
are in `MOBILE.md`.

```bash
cd mobile
npm install
npm run sync     # exports frontend/out and copies it into both apps
npm run apk      # Android debug APK (needs JDK 21 + Android SDK)
```

iOS needs macOS + Xcode: `npm run open:ios`.

A debug APK can be built on this machine: **`BolKhata-debug.apk`** (package
`pk.bolkhata.app`, minSdk 29, signed with the Android debug key, for local
development only). The APK to ship is **`BolKhata-release.apk`** (about 8.5 MB,
minSdk 29, signed with the release keystore) attached to the GitHub Release.
Install the debug build with `adb install -r BolKhata-debug.apk`.
It calls `http://192.168.1.11:8000`.

GitHub Releases use a **release-signed** APK from the Release Android APK workflow:
push a tag (`v1.1.0`), and the run attaches `BolKhata-release.apk`. It needs four
repository secrets for the keystore. The exact names and the commands that make the
keystore are in `MOBILE.md`, section 3.

For the phone, start the API on the local network with:

```bash
bash tools/run-backend-lan.sh
```

That listens on `0.0.0.0:8000` and uses the Python that Windows Firewall already
allows (see `MOBILE.md`). Rebuild the APK with `bash tools/build-android-apk.sh`; it
watches free disk space during the build and stops under 1 GB.

## Bugs found and fixed by the QA suite

- **`sawa paanch sau` gave 625, `paunay do hazar` gave 2,750.** `sawa` / `paune` /
  `dedh` were treated as standalone values. They now modify the number after them:
  525 and 1,750.
- **`baqi` in the sentence turned a payment into udhaar.** "2000 rupay jama karwa
  diye, baqi baad mein" was booked as new credit. Strong payment words now win.
- **Race condition on the balance.** Two entries at the same moment did a
  read-modify-write and lost money. Balance and stock are now changed with atomic
  `UPDATE ... SET x = x + delta`.
- **"Aaj Ki Wasooli" used the UTC day.** A 02:00 PKT payment fell into yesterday.
  Today is now midnight-to-midnight in Pakistan time (UTC+5).
- **`Ali Bhai` / `Ali sahab` could create a second profile.** Honorifics are
  stripped before matching, and a spoken first name is resolved to the saved
  full name. Two customers with the same first name now ask for the full name
  instead of guessing.
- **`2 liters cooking oil` stored the item as "Cooking".** Adjectives before the
  item name are skipped (`Tel`, `Surf`).
- **Nothing checked that a failed AI call could write a bad entry.** The tests now
  prove that `UNKNOWN`, zero amount or a missing name never reach the ledger.

## What the MVP does not do yet

- No offline write queue: a voice entry needs the backend reachable.
- Stock is reduced but never restocked automatically (no purchase entry yet).
- Currency is PKR only; there is no multi-currency or tax handling.
