# BolKhata AI — QA checklist (field testing)

Use this list before you give the app to a shopkeeper. Work through it in order.
Mark each line **PASS**, **FAIL** or **N/A**.

Automated tests cover the parser, the ledger maths, concurrency and the API.
They do **not** cover a real phone, a real voice or a real network. This list covers that gap.

Quick start for the automated part:

```bash
cd backend
.venv/Scripts/python.exe -m pytest -q          # Windows (122 passed, 2 skipped)
# or: .venv/bin/python -m pytest -q            # macOS / Linux
```

The 2 skipped tests are the live AI ones. They need a key and are run on purpose:
see **A0** below.

---

## A0. Live AI tests (optional, needs a key in `backend/.env`)

Run these once after the key is in place, and again whenever the model changes.
Without the environment variable they are **skipped**, so the normal suite stays
free and offline.

```bash
cd backend

# Real LLM only (parsing)
BOLKHATA_LIVE=1 .venv/Scripts/python.exe -m pytest tests/test_bolkhata.py -k live -v

# Real speech-to-text + real LLM, with a recording
BOLKHATA_LIVE=1 BOLKHATA_LIVE_AUDIO=/path/to/voice.m4a \
  .venv/Scripts/python.exe -m pytest tests/test_bolkhata.py -k live -v
```

| Test | What it proves | Mark |
| --- | --- | --- |
| `test_live_llm_extraction` | The real model is reached (`parser` is not `offline-rules`) and reads "sawa paanch sau" as **525**, intent ADD_UDHAAR, name Ali, 2 kg Cheeni |  |
| `test_live_speech_to_text` | The real Whisper endpoint accepts the audio file and returns a transcript; `stt_provider` is `groq` or `openai` |  |

- [ ] Both tests **PASS** with your key.
- [ ] Without `BOLKHATA_LIVE=1` the run says **2 skipped** (not failed).
- [ ] `BOLKHATA_LIVE=1` with no key fails with "live LLM was not reached".
- [ ] `BOLKHATA_LIVE=1` without `BOLKHATA_LIVE_AUDIO` skips only the speech test.
- [ ] The audio file is your own voice, not a robot voice, and the transcript is close to what you said. Write the transcript here: ________________________________

---

## A. Setup (10 minutes)

- [ ] Backend health: open `http://127.0.0.1:8000/api/health` → `{"status":"ok"}`.
- [ ] Demo data: `python -m app.seed` prints the 6 demo customers.
- [ ] App loads: `http://127.0.0.1:3000` shows the shop name, two summary cards and 6 customers.
- [ ] Paper khata: log in, open **📒 Purana khata (paper se)**, enter `Old Customer, 2500, 0321-111` on one line, tap **Purana khata load karen**. The customer appears with Rs 2,500 and no entries. Enter the same name again: it is skipped, not duplicated.
- [ ] Green dot next to the shop name (backend reachable).
- [ ] Stop the backend → reload the page → red dot and an error toast. Restart the backend → data returns.

## B. Voice on a real phone (the important part)

- [ ] Open the site over **HTTPS** on the phone (or `npx localtunnel --port 3000`).
      A plain `http://192.168.x.x` address blocks the microphone.
- [ ] Hold the big microphone button, say *"Ali bhai ke naam dedh hazar rupay 5 kilo chawal likh lo"*, release.
- [ ] First time: the browser asks for microphone permission → allow.
- [ ] Deny the permission once → the app shows a plain-language message and the text box still works.
- [ ] The confirm sheet shows: Ali Raza, Rs 1,500, `5 kg Chawal`, 1,500 → 2,500 baqaya.
- [ ] Tap **Theek Hai** → green toast with the Roman-Urdu sentence, card total rises by 1,500.
- [ ] Tap **Ghalat Hai** on the next entry → nothing changes in the list or the totals.
- [ ] Record in a noisy street/busy shop: the entry is still parsed, and the confidence bar is lower.
- [ ] Say nothing for 2 seconds → an "awaz nahi mili" style message, no crash.
- [ ] Hold the button for less than half a second → "bohat choti awaz" message, nothing is saved.
- [ ] Lock the phone while recording, then unlock → the app still works after the reload.

## C. Urdu and Roman-Urdu speech (say each one out loud)

| Say this | Expect |
| --- | --- |
| "Ali bhai ke naam dedh hazar rupay paanch kilo chawal likh lo" | Ali Raza, 1,500, 5 kg Chawal |
| "Usman ne dhai sau rupay jama karwa diye" | Wasooli, 250 |
| "sawa paanch sau rupay Bilal ke naam likh do" | 525, not 625 |
| "paunay do hazar ka udhaar Farhan ke naam" | 1,750, not 2,750 |
| "pachaas rupay Ayesha bibi ke khate mein likh do" | 50 |
| "Ahmed bhai ke account mein 2 litre cooking oil aur 1 pack surf ke 1450 rupay add kar do" | 1,450, 2 liter Tel, 1 pack Surf |
| "Bilal ko cheeni di hai" | "Samajh nahi aaya", save button disabled |
| "Ali sahab ne 500 rupay diye" | Wasooli, Ali Raza, 500 |
| "Hamza ka kitna baqaya hai?" | Balance answer, nothing saved |
| Urdu script, same sentences | Same result as Roman-Urdu |

Mark PASS only if the amount, the name and the items are all right. A wrong amount is a FAIL even if the app "looks" fine.

## D. Names and duplicates

- [ ] Say "Ali Bhai", then "Ali sahab", then "Ali" → the customer list still has one Ali.
- [ ] Add a real new customer ("Waqas bhai 300 rupay") → the sheet says **naya** and a new row appears.
- [ ] If the shop has two customers with the same first name ("Ali Raza" and "Ali Akbar"), saying only "Ali" must ask for the full name and must not pick one.
- [ ] Search box: type "bi" → only Bilal is listed. Type nonsense → "nahi mila" message.

## E. Money rules

- [ ] Udhaar: balance goes **up**, stock of that item goes **down** (check `GET /api/inventory`).
- [ ] Wasooli: balance goes **down**, stock does not change.
- [ ] Partial payment: 1,000 baqaya, pay 400 → 600 left.
- [ ] Overpayment: 500 baqaya, pay 800 → sheet shows −300 and the message says "advance".
- [ ] Pay the full amount → the message says "Khata ab clear hai".
- [ ] Amount of 0 or a missing amount → the confirm button is disabled; no row is saved.
- [ ] Udhaar entry of 5 kg Chawal → stock −5; delete that entry → stock back to before and balance back.
- [ ] Edit an udhaar entry from 5 kg Chawal to 2 kg Chawal + 1 liter Tel → Chawal net −2, Tel −1.
- [ ] Edit an udhaar entry to a wasooli → its goods go back into stock; edit a wasooli to udhaar with items → stock is cut.
- [ ] Delete or edit a wasooli entry → stock does not move.

## F. Two phones at the same time

- [ ] Open the app on two phones (same shop).
- [ ] Add 100 rupay udhaar on phone A, then on phone B, within one second.
- [ ] Refresh both → the total is +200, not +100.
- [ ] Automated guard: `tests/test_bolkhata.py::test_concurrent_udhaar_entries_do_not_lose_money`.

## G. WhatsApp reminder

- [ ] Tap 💬 on a customer with a balance → WhatsApp opens with the message filled in.
- [ ] The message has the correct name, shop and `Rs 1,550` style amount.
- [ ] The customer receives it (test with your own number).
- [ ] Tap 💬 on a customer with 0 balance → a toast, no WhatsApp.
- [ ] Customer without a phone number → WhatsApp opens without a recipient.

## H. Dashboard truth

- [ ] Total udhaar = sum of all positive balances (count them by hand once).
- [ ] Add a payment → "Aaj Ki Wasooli" rises by that amount.
- [ ] Add a payment at 01:00 PKT → it counts for **today**, not yesterday.
- [ ] Low-stock panel lists exactly the items at or below their threshold.
- [ ] Sell the last 5 kg of a low-stock item on udhaar → that item appears in the low-stock panel.

## I. APK and iOS build (see `MOBILE.md`)

- [ ] `cd mobile && npm install && npm run sync` finishes without errors.
- [ ] Build the debug APK, install it on a real Android phone (min Android 7 / API 24).
- [ ] First launch asks for microphone permission when you first hold the button.
- [ ] Voice entry works in the APK against the reachable backend URL.
- [ ] Airplane mode → clear error, no crash. Back online → works again.
- [ ] iOS: build in Xcode on a Mac, run on a device, same voice test.

## J. Before a real shop uses it

- [ ] All amounts checked by the shopkeeper for one week, side by side with the paper khata.
- [ ] API keys are in `.env` on the server, never in the app or in git.
- [ ] The backend has HTTPS and a strong password in front of `/api/*`.
- [ ] A daily database backup exists: `python -m app.backup_cli export khata-backup.json` in Task Scheduler / cron, or a copy of `bolkhata.db`.
- [ ] One restore was rehearsed on a copy: export, delete the rows, import, totals match.
- [ ] Every failed entry was written down by the tester (time, spoken sentence, what the app did).
