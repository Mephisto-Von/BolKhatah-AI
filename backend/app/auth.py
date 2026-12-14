"""One account per shop: a username, a password hash and a signed bearer token.

No database sessions and no extra libraries: the token is JSON + an HMAC-SHA256
signature, so a restart with the same AUTH_SECRET keeps everyone logged in.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import sys
import time
from typing import Optional

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import Shopkeeper

logger = logging.getLogger("bolkhata.auth")

PBKDF2_ROUNDS = 120_000
_secret: Optional[bytes] = None


def _secret_bytes() -> bytes:
    """AUTH_SECRET from .env, or a random one per process (tokens die on restart)."""
    global _secret
    configured = settings.auth_secret.strip()
    if configured:
        return configured.encode("utf-8")
    if _secret is None:
        _secret = secrets.token_urlsafe(32).encode("utf-8")
        # Loud on purpose: the random secret changes on restart, so every restart
        # logs the shop out. Set AUTH_SECRET in backend/.env before online use.
        msg = (
            "AUTH_SECRET is empty! Set AUTH_SECRET in backend/.env "
            "(python -c \"import secrets; print(secrets.token_urlsafe(32))\"). "
            "Every restart logs the shop out while it is empty."
        )
        logger.critical(msg)
        print("\n" + "!" * 70 + "\n  WARNING: " + msg + "\n" + "!" * 70 + "\n", file=sys.stderr, flush=True)
    return _secret


# --------------------------------------------------------------------------- #
# Passwords
# --------------------------------------------------------------------------- #

def hash_password(password: str) -> str:
    """Return 'pbkdf2$rounds$salt$hash', all base64url."""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS)
    enc = lambda raw: base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")  # noqa: E731
    return f"pbkdf2${PBKDF2_ROUNDS}${enc(salt)}${enc(digest)}"


def verify_password(password: str, stored: Optional[str]) -> bool:
    if not stored:
        return False
    try:
        scheme, rounds, salt_b64, hash_b64 = stored.split("$")
        if scheme != "pbkdf2":
            return False
        pad = lambda s: s + "=" * (-len(s) % 4)  # noqa: E731
        salt = base64.urlsafe_b64decode(pad(salt_b64))
        expected = base64.urlsafe_b64decode(pad(hash_b64))
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(rounds))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


# --------------------------------------------------------------------------- #
# Tokens
# --------------------------------------------------------------------------- #

def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def create_token(shopkeeper_id: int) -> str:
    payload = {
        "shop": int(shopkeeper_id),
        "exp": int(time.time()) + int(settings.token_ttl_hours * 3600),
    }
    body = _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = _b64(hmac.new(_secret_bytes(), body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{sig}"


def read_token(token: str) -> Optional[dict]:
    """Return the payload, or None when the token is malformed, forged or expired."""
    try:
        body, sig = token.split(".", 1)
        expected = _b64(hmac.new(_secret_bytes(), body.encode("ascii"), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            return None
        payload = json.loads(_unb64(body))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


def authenticate(db: Session, username: str, password: str) -> Optional[Shopkeeper]:
    shop = (
        db.query(Shopkeeper)
        .filter(Shopkeeper.username == (username or "").strip().lower())
        .one_or_none()
    )
    if shop is None or not verify_password(password, shop.password_hash):
        return None
    return shop


# --------------------------------------------------------------------------- #
# FastAPI dependency
# --------------------------------------------------------------------------- #

def current_shop(
    authorization: str = Header(default=""),
    db: Session = Depends(get_db),
) -> Shopkeeper:
    """The shop behind the 'Authorization: Bearer <token>' header."""
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise HTTPException(
            status_code=401,
            detail="Login karen: pehle /api/login se token len.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = read_token(token.strip())
    if payload is None:
        raise HTTPException(
            status_code=401,
            detail="Token galat ya purana hai. Dobara login karen.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    shop = db.get(Shopkeeper, int(payload["shop"]))
    if shop is None:
        raise HTTPException(status_code=401, detail="Yeh shop account maujood nahi.")
    return shop
