"""Email: the one irreversible action. Gated three ways.

1. The model has no send tool. Sending is a button the student presses after reading the
   exact email in a preview.
2. The recipient is fixed in code: the email address Canvas reports for the token owner
   (GET /users/self/profile), or in owner mode one address picked from the allow-list. It
   is never typed by anyone and never read from course data, so neither a visitor nor
   injected text can make the app email someone else. The app sends real email only to
   addresses on the allow-list (OWNER_EMAILS); app.py checks it again at the moment of sending.
3. Rate limits per session, per recipient and per server (see chief.budget.Ledger). The
   per-recipient counter is keyed by a salted hash (HMAC-SHA256), never by the address, so
   no email address is written to disk. Salt: MAIL_HASH_SALT, or random per process.
Demo mode never sends: it writes to an in-app outbox.

SMTP settings come from the environment / Streamlit secrets:
SMTP_HOST, SMTP_PORT (587 STARTTLS or 465 SSL), SMTP_USER, SMTP_PASSWORD, SMTP_FROM.

The scheduled digest (chief.digest) uses the same send(), with the student's own SMTP
settings and EMAIL_TO, and attaches the deadlines calendar (.ics).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from .budget import Ledger, env_int

ADDRESS_RE = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,24}$")
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024        # all attachments of one email together
_MIME_RE = re.compile(r"^[a-z0-9][a-z0-9.+\-]{0,63}/[a-z0-9][a-z0-9.+\-]{0,63}$")
_FILENAME_BAD = re.compile(r"[^A-Za-z0-9._\- ]")


# Key for the per-recipient rate-limit bucket. A restart with a random salt resets that
# limit, which is acceptable: the ledger itself resets on Streamlit Cloud restarts.
_SALT = (os.environ.get("MAIL_HASH_SALT") or "").encode("utf-8") or os.urandom(32)


class MailError(Exception):
    """Safe to show."""


def recipient_key(addr: str) -> str:
    """Salted hash of an address, for rate-limit buckets (the address itself is never stored)."""
    return hmac.new(_SALT, str(addr).strip().lower().encode("utf-8"), hashlib.sha256).hexdigest()[:32]


def smtp_configured() -> bool:
    return all(os.environ.get(k) for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM"))


def valid_recipient(addr: str) -> bool:
    return isinstance(addr, str) and len(addr) <= 254 and bool(ADDRESS_RE.match(addr))


def check_limits(ledger: Ledger, session_id: str, recipient: str) -> None:
    """Record one send in every limit, or raise MailError (and record nothing)."""
    per_to = env_int("MAIL_PER_RECIPIENT_PER_DAY", 3)
    buckets = [
        (f"mail:session:{session_id}", env_int("MAIL_PER_SESSION_PER_HOUR", 2), 3600,
         "You already sent your plan recently. Try again in an hour."),
        (f"mail:to:{recipient_key(recipient)}", per_to, 86400,
         f"This address already received {per_to} plans today."),
        ("mail:global", env_int("MAIL_GLOBAL_PER_DAY", 40), 86400,
         "The app reached its daily email limit. Download the plan instead."),
    ]
    full = ledger.hit_all([(b, n, w) for b, n, w, _ in buckets])
    if full is not None:
        raise MailError(next(msg for b, _, _, msg in buckets if b == full))


def _attachment_filename(name: object) -> str:
    """A plain file name for the Content-Disposition header (no path, no odd characters)."""
    base = str(name or "").replace("\\", "/").split("/")[-1]
    base = _FILENAME_BAD.sub("_", base).strip(" .")[:100]
    return base or "attachment"


def _smtp_port() -> int:
    raw = (os.environ.get("SMTP_PORT") or "").strip() or "587"
    if not (raw.isascii() and raw.isdigit() and 0 < int(raw) < 65536):
        raise MailError("SMTP_PORT must be a port number (587 or 465).")
    return int(raw)


def send(recipient: str, subject: str, text: str, html_body: str,
         attachments: list[tuple[str, bytes, str]] | None = None) -> str:
    """Send one email. Returns the Message-ID. Raises MailError.

    `attachments`: optional (filename, data, mime type) tuples, e.g.
    ("deadlines.ics", b"BEGIN:VCALENDAR...", "text/calendar"); 10 MB in total at most."""
    if not smtp_configured():
        raise MailError("Email sending is not configured on this server.")
    if not valid_recipient(recipient):
        raise MailError("Canvas did not provide a valid email address for this account.")
    files: list[tuple[str, bytes, str, str]] = []
    total = 0
    for att in attachments or []:
        if not (isinstance(att, (tuple, list)) and len(att) == 3 and isinstance(att[1], (bytes, bytearray))):
            raise MailError("An attachment must be (filename, bytes, mime type).")
        name, data, mime = att
        total += len(data)
        if total > MAX_ATTACHMENT_BYTES:
            raise MailError("The attachments are too large to email.")
        mime = str(mime or "").strip().lower()
        if not _MIME_RE.match(mime):
            mime = "application/octet-stream"
        maintype, subtype = mime.split("/", 1)
        files.append((_attachment_filename(name), bytes(data), maintype, subtype))
    port = _smtp_port()
    sender = os.environ["SMTP_FROM"]
    msg = EmailMessage()
    msg["Subject"] = subject.replace("\n", " ")[:150]
    msg["From"] = formataddr(("Semester chief of staff", sender))
    msg["To"] = recipient
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1])
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")
    for fname, data, maintype, subtype in files:
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=fname)
    host = os.environ["SMTP_HOST"]
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=20, context=ssl.create_default_context()) as s:
                s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
                s.send_message(msg, to_addrs=[recipient])
        else:
            with smtplib.SMTP(host, port, timeout=20) as s:
                s.starttls(context=ssl.create_default_context())
                s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
                s.send_message(msg, to_addrs=[recipient])
    except (smtplib.SMTPException, OSError) as e:
        raise MailError(f"The email could not be sent ({type(e).__name__}).")
    return msg["Message-ID"]
