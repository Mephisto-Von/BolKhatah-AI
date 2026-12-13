"""Tests for the Urdu / Roman-Urdu parser and the ledger maths.

Run from the backend folder:  .venv/Scripts/python.exe -m pytest -q
"""

from __future__ import annotations

import pytest

from app.nlp_offline import parse_transcript

KNOWN = ["Ali Raza", "Usman Tariq", "Bilal Ahmed", "Farhan Iqbal", "Ayesha Bibi", "Hamza Khan"]

# The five realistic karyana-store transcripts from the MVP brief.
TEST_CASES = [
    {
        # A saved customer is matched to the full ledger name.
        "transcript": "Ali bhai ke naam 1500 rupay 5 kilo chawal ke likh lo",
        "intent": "ADD_UDHAAR",
        "name": "Ali Raza",
        "amount": 1500.0,
        "items": [{"name": "Chawal", "quantity": 5.0, "unit": "kg"}],
    },
    {
        "transcript": "Usman ne 800 rupay jama karwa diye",
        "intent": "RECORD_PAYMENT",
        "name": "Usman Tariq",
        "amount": 800.0,
        "items": [],
    },
    {
        "transcript": "Bilal ke naam dedh hazar rupay ka udhaar likh do, paanch kilo cheeni aur do liter tel",
        "intent": "ADD_UDHAAR",
        "name": "Bilal Ahmed",
        "amount": 1500.0,
        "items": [
            {"name": "Cheeni", "quantity": 5.0, "unit": "kg"},
            {"name": "Tel", "quantity": 2.0, "unit": "liter"},
        ],
    },
    {
        "transcript": "dhai sau rupay Farhan se wasool ho gaye",
        "intent": "RECORD_PAYMENT",
        "name": "Farhan Iqbal",
        "amount": 250.0,
        "items": [],
    },
    {
        # A known customer is matched to the name saved in the ledger.
        "transcript": "Ayesha bibi ke khate mein aath sau rupay likh do aur ek pack doodh",
        "intent": "ADD_UDHAAR",
        "name": "Ayesha Bibi",
        "amount": 800.0,
        "items": [{"name": "Doodh", "quantity": 1.0, "unit": "pack"}],
    },
]


@pytest.mark.parametrize("case", TEST_CASES, ids=lambda c: c["intent"] + "-" + str(c["amount"]))
def test_transcripts(case):
    parsed = parse_transcript(case["transcript"], known_customers=KNOWN)

    assert parsed.intent == case["intent"], parsed
    assert parsed.customer_name == case["name"], parsed
    assert parsed.amount_pkr == case["amount"], parsed
    assert parsed.items == case["items"], parsed
    assert parsed.confirmation_message_urdu
    assert 0.0 < parsed.confidence_score <= 1.0


def test_confirmation_contains_amount_and_name():
    parsed = parse_transcript(TEST_CASES[0]["transcript"], KNOWN)
    assert "Ali" in parsed.confirmation_message_urdu
    assert "1,500 PKR" in parsed.confirmation_message_urdu


def test_check_balance_intent():
    parsed = parse_transcript("Hamza ka kitna baqaya hai?", KNOWN)
    assert parsed.intent == "CHECK_BALANCE"
    assert parsed.customer_name == "Hamza Khan"


def test_urdu_script_transcript():
    parsed = parse_transcript("علی کے نام پانچ سو روپے چاول لکھ دو", KNOWN)
    assert parsed.intent == "ADD_UDHAAR"
    assert parsed.customer_name == "Ali Raza"
    assert parsed.amount_pkr == 500.0


def test_spoken_numbers():
    assert parse_transcript("dedh hazar rupay Ali ke naam").amount_pkr == 1500.0
    assert parse_transcript("dhai sau rupay Ali ne diye").amount_pkr == 250.0
    assert parse_transcript("sawa hazar rupay Ali ke naam").amount_pkr == 1250.0
    assert parse_transcript("1.5k rupay Ali ke naam").amount_pkr == 1500.0
    assert parse_transcript("ek hazar paanch sau rupay Ali ke naam").amount_pkr == 1500.0


def test_noisy_transcript_does_not_crash():
    parsed = parse_transcript("hmm kya bol rahe hain bhai", KNOWN)
    assert parsed.intent == "UNKNOWN"
    assert parsed.confirmation_message_urdu


def test_empty_transcript():
    parsed = parse_transcript("   ", KNOWN)
    assert parsed.intent == "UNKNOWN"
    assert parsed.warnings
