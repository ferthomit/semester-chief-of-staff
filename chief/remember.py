"""Remember a student's Canvas connection on their own browser, so they paste the token once.

The browser keeps the connection (Canvas host, token, calendar link, short names) in its local
storage, encrypted and signed with a key only the server has (Fernet: AES + HMAC). The server
stores nothing: on each visit a tiny component (`mount`) hands the sealed value to the server,
which decrypts it in memory and connects. Someone who copies the value gets no token, but the
value itself works as a key to this app for that student's courses: that is why the student
can choose not to be remembered (a shared computer), and why it ends MAX_DAYS after the token
was pasted, however often the app is used (an absolute limit, not a sliding one). It also ends
when Canvas rejects the token (the value is deleted), on Disconnect, or when the server key
changes.

The key: REMEMBER_SECRET (its only use), else an older secret for compatibility. A secret that
also serves another purpose (an API key teammates share, the owner passcode) works, but anyone
who knows it could open a copied value: set REMEMBER_SECRET on the deploy.

Local storage, not a cookie: Streamlit Community Cloud does not pass the browser's cookies to
the app (tested Nov 29), and a cookie would travel with every request.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys
import time
import types
from typing import Optional

MAX_DAYS = 90                    # MIT Canvas tokens last at most 90 days
MAX_VALUE = 3500
STORAGE_KEY = "semester-chief-of-staff/canvas"
_SECRETS = ("REMEMBER_SECRET", "COOKIE_SECRET", "CLIENT_HASH_SALT", "SHARED_LLM_API_KEY", "OWNER_PASSCODE")
_LABEL = b"semester-chief-of-staff/remember-canvas/v1"

# Runs in the student's browser on every page run. `want`: a sealed value to store, "" to
# delete, null to leave as is. `expect` (a string): write only if storage still holds exactly
# that (another tab's Disconnect is never undone); null: write anyway (Connect, Disconnect).
# Reports what is stored only when the server's copy (`known`) differs, so it never loops;
# storage that is blocked (private windows) reports "".
_JS = """
export default function(component) {
  const { data, setStateValue } = component;
  const KEY = %s;
  let saved = "";
  try {
    const want = data ? data.want : null;
    const expect = data ? data.expect : null;
    if (typeof want === "string" &&
        (typeof expect !== "string" || (window.localStorage.getItem(KEY) || "") === expect)) {
      if (want) window.localStorage.setItem(KEY, want); else window.localStorage.removeItem(KEY);
    }
    saved = window.localStorage.getItem(KEY) || "";
  } catch (e) {
    saved = "";
  }
  const known = data ? data.known : null;
  if (known !== saved) setStateValue("saved", saved);
}
""" % json.dumps(STORAGE_KEY)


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
    """Encrypt `data`. Its "i" (when the token was first pasted, Unix seconds) is kept when
    re-sealing, so MAX_DAYS counts from the paste, not from the last visit."""
    f = _fernet()
    if f is None:
        return None
    data = dict(data)
    if not isinstance(data.get("i"), int) or isinstance(data.get("i"), bool):
        data["i"] = int(time.time())
    value = f.encrypt(json.dumps(data, separators=(",", ":")).encode("utf-8")).decode("ascii")
    return value if len(value) <= MAX_VALUE else None


def unseal(value: object) -> Optional[dict]:
    """The connection, or None (missing, tampered with, older than MAX_DAYS, other key)."""
    f = _fernet()
    if f is None or not isinstance(value, str) or not value or len(value) > MAX_VALUE:
        return None
    try:
        from cryptography.fernet import InvalidToken
        data = json.loads(f.decrypt(value.encode("ascii"), ttl=MAX_DAYS * 86400))
    except (InvalidToken, ValueError, UnicodeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("u"), str) or not isinstance(data.get("t"), str):
        return None
    issued = data.get("i")
    if isinstance(issued, int) and not isinstance(issued, bool):
        age = time.time() - issued
        if age > MAX_DAYS * 86400 or age < -86400:     # too old, or issued "in the future"
            return None
    return data


def _component():
    """Registered once per server process (app.py runs again on every click)."""
    state = sys.modules.setdefault("_semester_chief_state", types.ModuleType("_semester_chief_state"))
    name = "browser_memory_" + hashlib.sha256(_JS.encode()).hexdigest()[:8]
    comp = getattr(state, name, None)
    if comp is None:
        import streamlit as st
        comp = st.components.v2.component(name, js=_JS)
        setattr(state, name, comp)
    return comp


KEY = "browser_memory"


def read() -> Optional[str]:
    """What this browser last reported it stores ("" = nothing), or None before its first
    answer of the visit (and with no browser at all). Readable before `mount` in a run."""
    try:
        import streamlit as st
        state = st.session_state.get(KEY)
        value = state.get("saved") if hasattr(state, "get") else None
    except Exception:
        return None
    return value if isinstance(value, str) and len(value) <= MAX_VALUE else None


def mount(want: Optional[str], known: Optional[str], expect: Optional[str] = None) -> None:
    """Draw the component (once per run): store `want` in the browser if it is a string, and,
    if `expect` is a string, only while the browser still holds `expect` (compare-and-swap)."""
    try:
        _component()(key=KEY, data={"want": want, "known": known, "expect": expect}, on_saved_change=lambda: None)
    except Exception:
        pass
