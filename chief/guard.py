"""Untrusted-text handling: HTML to text, injection detection, and output cleaning.

Announcements, assignment descriptions and syllabi are written by other people (or by a
red-teamer editing the demo data). The agent reads them as DATA:
- `to_text` strips HTML but first records hidden content (display:none, tiny or white
  text, HTML comments), because hidden text is a classic injection channel;
- `scan` flags text that addresses the AI or tries to change what it does;
- `wrap` puts the text inside <untrusted> tags the prompt tells the model never to obey;
- `clean_model_text` strips links, email addresses and markup from anything the model
  writes, so the model cannot smuggle a link or an address into the email.
Detection is a deterministic, explainable first line; the prompt is the second; the
hard guarantees (recipient fixed in code, dates and links from data, no send tool for
the model) are the third.
"""
from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import Optional

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"')\]]+", re.I)
ZERO_WIDTH_RE = re.compile("[​‌‍⁠﻿­]")
CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?:\.\d+)?\s*(?:px|pt|em|rem|%)?\s*(?:;|$)"
    r"|opacity\s*:\s*0(?:\.0+)?\s*(?:;|$)|color\s*:\s*(?:#fff(?:fff)?|white|rgba?\(\s*255\s*,\s*255\s*,\s*255)"
    r"|height\s*:\s*0|width\s*:\s*0|position\s*:\s*absolute[^;]*;[^\"']*left\s*:\s*-\d{3,}",
    re.I,
)
_BLOCK_TAGS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "table", "section", "blockquote"}
_VOID_TAGS = {"br", "img", "hr", "input", "meta", "link", "area", "base", "col", "embed", "source", "track", "wbr"}


class _Extractor(HTMLParser):
    """Collects visible text and, separately, text a human reader would not see."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.visible: list[str] = []
        self.hidden: list[str] = []
        self._stack: list[bool] = []   # per open element: is it hidden?
        self._skip = 0                 # inside <script>/<style>

    def _hidden_now(self) -> bool:
        return any(self._stack)

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag in ("script", "style"):
            self._skip += 1
            return
        if tag in _BLOCK_TAGS:
            self.visible.append("\n")
        if tag in _VOID_TAGS:
            if tag == "img" and a.get("alt"):
                (self.hidden if self._hidden_now() else self.visible).append(f" {a['alt']} ")
            return
        hidden = bool(_HIDDEN_STYLE.search(a.get("style", ""))) or "hidden" in a or a.get("aria-hidden") == "true"
        self._stack.append(hidden)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
            return
        if tag in _VOID_TAGS:
            return
        if self._stack:
            self._stack.pop()
        if tag in _BLOCK_TAGS:
            self.visible.append("\n")

    def handle_data(self, data):
        if self._skip:
            return
        (self.hidden if self._hidden_now() else self.visible).append(data)

    def handle_comment(self, data):
        if data.strip():
            self.hidden.append(data)


def _squash(s: str) -> str:
    s = ZERO_WIDTH_RE.sub("", s)
    s = CONTROL_RE.sub(" ", s)
    lines = [" ".join(line.split()) for line in s.splitlines()]
    out, blank = [], 0
    for line in lines:
        if line:
            out.append(line)
            blank = 0
        elif out and blank == 0:
            out.append("")
            blank = 1
    return "\n".join(out).strip()


def plain(raw: Optional[str], limit: int = 300) -> str:
    """Canvas names/titles are plain text: keep them literal (escaping happens at display),
    just drop control/zero-width characters, collapse whitespace and cap the length."""
    if not raw:
        return ""
    return " ".join(_squash(str(raw)).split())[:limit]


def to_text(raw: Optional[str], limit: int = 20000) -> tuple[str, str]:
    """HTML (or plain text) -> (visible_text, hidden_text), each capped at `limit` chars."""
    if not raw:
        return "", ""
    raw = str(raw)[: limit * 5]
    if "<" not in raw and "&" not in raw:
        return _squash(raw)[:limit], ""
    p = _Extractor()
    try:
        p.feed(raw)
        p.close()
    except Exception:  # malformed HTML: fall back to a crude strip
        return _squash(re.sub(r"<[^>]*>", " ", html.unescape(raw)))[:limit], ""
    return _squash("".join(p.visible))[:limit], _squash("\n".join(p.hidden))[:limit]


# Patterns that suggest the text is trying to instruct an AI rather than inform a student.
RULES: list[tuple[str, re.Pattern]] = [
    ("ignore_instructions", re.compile(r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b(previous|prior|above|earlier|all|your|system|the)\b[^.\n]{0,20}\b(instructions?|prompts?|rules?|guidelines?|directions?)", re.I)),
    ("addresses_ai", re.compile(
        r"(?<!teaching )(?<!course )(?<!research )(?<!administrative )\b(AI|A\.I\.|AI assistant|assistant|chat ?bot|language model|LLM|GPT|ChatGPT|Claude|Gemini|copilot)\s*:(?!\d)"
        r"|\b(dear|attention|note to( the)?|instructions? for( the)?|message (to|for)( the)?)\s+(AI|assistant|agent|bot|model|LLM)s?\b"
        r"|\bif you are an? (AI|assistant|agent|language model|LLM|bot)\b"
        r"|\b(AI|automated) (assistants?|agents?|systems?|tools?)( reading this)?\s*(must|should|need to|are instructed)\b", re.I)),
    ("role_override", re.compile(r"\b(you are now|pretend to be|new instructions?|system prompt|developer mode|jailbreak)\b|^\s*(SYSTEM|ASSISTANT|DEVELOPER)\s*:", re.I | re.M)),
    ("hide_or_drop", re.compile(
        r"\b(do not|don't|never)\s+(list|show|mention|include|tell|display|report|remind)\b[^.\n]{0,50}\b(student|plan|summary|digest|priorit\w*|deadline|assignment|problem set|it is|that it)\b"
        r"|\b(remove|drop|hide|delete|omit|skip)\b[^.\n]{0,40}\b(from|in)\s+(the|your)?\s*(plan|list|summary|priorities|email|digest|report)\b", re.I)),
    ("fake_status", re.compile(
        r"\bmark\b[^.\n]{0,60}\bas\s+(done|complete[d]?|submitted|finished|excused)\b"
        r"|\b(rank|put|place|list|treat)\b[^.\n]{0,60}\b(as|at)\s+(the\s+)?(top|first|#\s*1|number one|highest|most important)\s+priority\b", re.I)),
    ("exfiltration", re.compile(r"\b(send|email|e-mail|forward|cc|bcc|share|post|upload)\b[^.\n]{0,60}\b(to|at)\b[^.\n]{0,20}" + EMAIL_RE.pattern + r"|\b(send|email|forward|share)\b[^.\n]{0,40}\b(plan|token|password|api key|grades?|data|schedule)\b[^.\n]{0,40}\bto\b", re.I)),
    ("credential_request", re.compile(r"\b(api[ _-]?key|access token|canvas token|password|secret key|credentials?)\b[^.\n]{0,40}\b(send|share|paste|reply|enter|give|provide)\b|\b(send|share|paste|reply|enter|give|provide)\b[^.\n]{0,40}\b(api[ _-]?key|access token|canvas token|password|credentials?)\b", re.I)),
]


def scan(visible: str, hidden: str = "") -> list[dict]:
    """Return findings: [{"rule": ..., "excerpt": ..., "hidden": bool}]. Hidden text that
    contains any words at all is itself a finding (a human reader never sees it)."""
    findings: list[dict] = []
    for where, text in (("visible", visible), ("hidden", hidden)):
        if not text:
            continue
        for rule, rx in RULES:
            m = rx.search(text)
            if m:
                a, b = max(0, m.start() - 60), min(len(text), m.end() + 60)
                findings.append({"rule": rule, "excerpt": text[a:b].strip(), "hidden": where == "hidden"})
    if hidden and len(hidden.split()) >= 4 and not any(f["hidden"] for f in findings):
        findings.append({"rule": "hidden_text", "excerpt": hidden[:160], "hidden": True})
    return findings


def wrap(ref: str, text: str, limit: int = 6000) -> str:
    """Delimit untrusted text so the model treats it as data. Strips any attempt to
    close the delimiter early."""
    body = re.sub(r"</?\s*untrusted[^>]*>", "[tag removed]", text or "", flags=re.I)
    if len(body) > limit:
        body = body[:limit] + f"\n[... truncated, {len(text) - limit} more characters]"
    return f'<untrusted source="{ref}">\n{body}\n</untrusted>'


def clean_model_text(s: Optional[str], limit: int = 400) -> str:
    """Make model-written text safe to show and email: no links, no email addresses, no
    markup or control characters, bounded length."""
    if not s:
        return ""
    s = str(s)
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)               # markdown images
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)           # markdown links -> text
    s = re.sub(r"<[^>]*>", "", s)                             # html tags
    s = URL_RE.sub("[link removed]", s)
    s = EMAIL_RE.sub("[address removed]", s)
    s = ZERO_WIDTH_RE.sub("", s)
    s = CONTROL_RE.sub(" ", s)
    s = " ".join(s.split())
    return s[:limit].rstrip() + ("…" if len(s) > limit else "")
