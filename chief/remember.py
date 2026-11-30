"""Remember a student's Canvas connection on their own browser, so they paste the token once.

The browser keeps one cookie holding the connection (Canvas host, token, calendar link, short
names) encrypted and signed with a key only the server has (Fernet: AES + HMAC). The server
stores nothing: on the next visit the browser sends the cookie, the server decrypts it in memory
and connects. Someone who copies the cookie gets no token, only what this read-only app shows.
It ends when the token expires (Canvas rejects it: the cookie is deleted), after COOKIE_DAYS,
on Disconnect, or when the server key changes.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
from typing import Optional

# "__Host-": the browser refuses this cookie from any other site, sibling *.streamlit.app apps included
# (it must be Secure, Path=/ and have no Domain).
COOKIE = "__Host-cos_canvas"
COOKIE_DAYS = 90                 # MIT Canvas tokens last at most 90 days
MAX_COOKIE = 3500                # browsers drop cookies over ~4 KB
_SECRETS = ("COOKIE_SECRET", "CLIENT_HASH_SALT", "SHARED_LLM_API_KEY", "OWNER_PASSCODE")
_LABEL = b"semester-chief-of-staff/remember-canvas/v1"


def _fernet():
    """None when the server has no secret to derive a key from (then nothing is remembered)."""
    secret = next((os.environ[k] for k in _SECRETS if os.environ.get(k)), "")
    if len(secret) < 12:
        return None
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        return None
    raw = hmac.new(secret.encode("utf-8"), _LABEL, hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(raw))


def available() -> bool:
    return _fernet() is not None


def seal(data: dict) -> Optional[str]:
    f = _fernet()
    if f is None:
        return None
    value = f.encrypt(json.dumps(data, separators=(",", ":")).encode("utf-8")).decode("ascii")
    return value if len(value) <= MAX_COOKIE else None


def unseal(value: object) -> Optional[dict]:
    """The connection, or None (missing, tampered with, older than COOKIE_DAYS, other key)."""
    f = _fernet()
    if f is None or not isinstance(value, str) or not value or len(value) > MAX_COOKIE:
        return None
    try:
        from cryptography.fernet import InvalidToken
        data = json.loads(f.decrypt(value.encode("ascii"), ttl=COOKIE_DAYS * 86400))
    except (InvalidToken, ValueError, UnicodeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("u"), str) or not isinstance(data.get("t"), str):
        return None
    return data


def request_cookie(name: str = COOKIE) -> Optional[str]:
    """The cookie the browser sent when this page opened (Streamlit reads it once per session)."""
    try:
        import streamlit as st
        value = st.context.cookies.get(name)
    except Exception:
        return None
    return value if isinstance(value, str) else None


def cookie_script(value: Optional[str]) -> str:
    """JavaScript that stores (value) or deletes (None) the cookie on this browser. The value is
    Fernet output (URL-safe base64), so it cannot break out of the string."""
    if value is not None and not all(c.isalnum() or c in "-_=" for c in value):
        value = None
    body = (f"{COOKIE}={value}; Max-Age={COOKIE_DAYS * 86400}" if value else f"{COOKIE}=; Max-Age=0")
    return f"<script>document.cookie = {json.dumps(body + '; Path=/; Secure; SameSite=Strict')};</script>"
