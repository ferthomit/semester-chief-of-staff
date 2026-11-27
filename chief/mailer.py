"""Email: the one irreversible action. Gated three ways.

1. The model has no send tool. Sending is a button the student presses after reading the
   exact email in a preview.
2. The recipient is fixed in code: the email address Canvas reports for the token owner
   (GET /users/self/profile). It is never typed by anyone and never read from course data,
   so neither a visitor nor injected text can make the app email someone else.
3. Rate limits per session, per recipient and per server (see chief.budget.Ledger).
Demo mode never sends: it writes to an in-app outbox.

SMTP settings come from the environment / Streamlit secrets:
SMTP_HOST, SMTP_PORT (587 STARTTLS or 465 SSL), SMTP_USER, SMTP_PASSWORD, SMTP_FROM.
"""
from __future__ import annotations

import os
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from .budget import Ledger, env_int

ADDRESS_RE = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,24}$")


class MailError(Exception):
    """Safe to show."""


def smtp_configured() -> bool:
    return all(os.environ.get(k) for k in ("SMTP_HOST", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM"))


def valid_recipient(addr: str) -> bool:
    return isinstance(addr, str) and len(addr) <= 254 and bool(ADDRESS_RE.match(addr))


def check_limits(ledger: Ledger, session_id: str, recipient: str) -> None:
    if not ledger.hit(f"mail:session:{session_id}", env_int("MAIL_PER_SESSION_PER_HOUR", 2), 3600):
        raise MailError("You already sent your plan recently. Try again in an hour.")
    if not ledger.hit(f"mail:to:{recipient.lower()}", env_int("MAIL_PER_RECIPIENT_PER_DAY", 3), 86400):
        raise MailError("This address already received 3 plans today.")
    if not ledger.hit("mail:global", env_int("MAIL_GLOBAL_PER_DAY", 40), 86400):
        raise MailError("The app reached its daily email limit. Download the plan instead.")


def send(recipient: str, subject: str, text: str, html_body: str) -> str:
    """Send one email. Returns the Message-ID. Raises MailError."""
    if not smtp_configured():
        raise MailError("Email sending is not configured on this server.")
    if not valid_recipient(recipient):
        raise MailError("Canvas did not provide a valid email address for this account.")
    sender = os.environ["SMTP_FROM"]
    msg = EmailMessage()
    msg["Subject"] = subject.replace("\n", " ")[:150]
    msg["From"] = formataddr(("Semester chief of staff", sender))
    msg["To"] = recipient
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1])
    msg.set_content(text)
    msg.add_alternative(html_body, subtype="html")
    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "587"))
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
