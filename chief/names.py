"""Course labels a student recognizes: the course number with a short name next to it.

    "15.456_FA26" / "15.456 Financial Engineering"              -> "15.456 Fin Eng"
    "15.457 Advanced Analytics of Finance"                       -> "15.457 AAOF"
    "15.776 Intensive Hands-on Deep Learning"                    -> "15.776 HODL"
    "15.431 Entrepreneurial Finance and Venture Capital"         -> "15.431 EFVC"
    "15.S50 SSIM: Leading Agentic AI Transformation"             -> "15.S50 SSIM"

Short names are at most 8 characters: two-word names are shortened word by word ("CorpFin",
"FinMkts"), longer ones become an acronym ("AAOF", "EFVC"), and an all-caps prefix before a
colon or an acronym in brackets is used as is ("SSIM"). Students can override any of them.
Course names come from Canvas (untrusted): only letters, digits, spaces, '.', '&' and '-'
survive into a label.
"""
from __future__ import annotations

import re
from typing import Optional

MAX_SHORT = 8

# A course number: MIT style ("15.425", "15.S50", "6.3900", "21W.031") or "FIN 556".
_MIT_NUMBER = re.compile(r"\b\d{1,2}[A-Z]?\.[0-9A-Z]{2,5}\b")
_TERM_SUFFIX = re.compile(r"[\s_\-/]+(?:FA|SP|SU|WI|F|S|IAP)\s?'?\d{2,4}\b.*$", re.I)
_GENERIC_NUMBER = re.compile(r"^[A-Z]{2,5}[\s\-]?\d{2,4}[A-Z]?$")

# Well-known pairs, written the way students say them.
_PHRASES = {
    "corporate finance": "CorpFin",
    "financial engineering": "Fin Eng",
    "financial markets": "FinMkts",
    "financial accounting": "FinAcct",
    "managerial accounting": "MgrAcct",
    "machine learning": "ML",
    "deep learning": "DL",
    "venture capital": "VC",
    "private equity": "PE",
    "real estate": "RE",
}
_WORDS = {
    "accounting": "Acct", "advanced": "Adv", "analysis": "Anlys", "analytics": "Anlyt", "applied": "Appl",
    "behavioral": "Behav", "business": "Bus", "capital": "Cap", "communication": "Comm", "computer": "Comp",
    "corporate": "Corp", "data": "Data", "derivatives": "Deriv", "design": "Des", "development": "Dev",
    "economics": "Econ", "engineering": "Eng", "entrepreneurship": "Entrep", "entrepreneurial": "Entrep",
    "equity": "Eq", "finance": "Fin", "financial": "Fin", "income": "Inc", "information": "Info",
    "international": "Intl", "introduction": "Intro", "investment": "Inv", "investments": "Inv",
    "leadership": "Lead", "management": "Mgmt", "marketing": "Mktg", "markets": "Mkts", "mathematics": "Math",
    "microeconomics": "Micro", "macroeconomics": "Macro", "negotiation": "Negot", "operations": "Ops",
    "organizations": "Orgs", "organizational": "Org", "portfolio": "Port", "probability": "Prob",
    "programming": "Prog", "psychology": "Psych", "science": "Sci", "statistics": "Stats", "strategy": "Strat",
    "systems": "Sys", "technology": "Tech", "valuation": "Val",
}
_STOP = {"and", "&", "the", "a", "an", "for", "to", "in", "with", "at", "on"}   # "of" stays: AAOF
_LEADING = re.compile(r"^(?:intensive|introduction to|intro to|topics in|special topics in|seminar in|"
                      r"special seminar in|workshop in)\s+", re.I)
_PREFIX_ACRONYM = re.compile(r"^([A-Z][A-Z0-9&]{1,7})\s*:\s*\S")      # "SSIM: Leading ..."
_BRACKET_ACRONYM = re.compile(r"\(([A-Z][A-Z0-9&]{1,7})\)")           # "... (HODL)"


def _clean(s: object, limit: int = 120) -> str:
    s = re.sub(r"[^\w\s.&:\-()']", " ", str(s or ""))[:limit]
    return " ".join(s.split())


def course_number(code: object, name: object) -> str:
    """'15.456' from '15.456_FA26' or '15.456 Financial Engineering'; 'FIN 556' from 'FIN 556'."""
    for s in (_clean(code), _clean(name)):
        m = _MIT_NUMBER.search(s)
        if m:
            return m.group(0)
    code_s = _TERM_SUFFIX.sub("", _clean(code)).strip(" _-")
    return code_s if _GENERIC_NUMBER.match(code_s) else ""


def course_title(code: object, name: object) -> str:
    """The name without the number, a term suffix or a section: 'Financial Engineering'."""
    t = _clean(name)
    num = course_number(code, name)
    if num:
        t = re.sub(r"^" + re.escape(num) + r"\b[\s_:\-]*(?:[A-Z]{2}\d{2}\b[\s:\-]*)?", "", t).strip()
    t = re.sub(r"\s*[\(\[]?\b(?:section|sec|lecture|recitation)\s*[\w.]*[\)\]]?\s*$", "", t, flags=re.I)
    return t.strip(" -:") or _clean(code)


def short_name(code: object, name: object) -> str:
    """At most MAX_SHORT characters; '' when nothing sensible can be made."""
    title = course_title(code, name)
    m = _PREFIX_ACRONYM.match(title) or _BRACKET_ACRONYM.search(title)
    if m:
        return m.group(1)[:MAX_SHORT]
    t = _LEADING.sub("", title.split(":")[0] if ":" in title and len(title.split(":")[0]) > 3 else title)
    t = re.sub(r"\(.*?\)", " ", t)
    low = " ".join(t.lower().split())
    if low in _PHRASES:
        return _PHRASES[low]
    words = [w for w in re.split(r"[\s/]+", t) if w and w.lower() not in _STOP]
    parts = [p for w in words for p in w.split("-") if p]          # "Hands-on" -> Hands, on
    if not parts:
        return ""
    if len(words) <= 2:
        out = "".join(_WORDS.get(w.lower(), w[:4].capitalize() if len(w) > 5 else w.capitalize())
                      for w in words)
        if len(out) <= MAX_SHORT:
            return out
    acro = "".join(p if (p.isupper() and len(p) <= 4) else p[0].upper() for p in parts)
    return acro[:MAX_SHORT]


def label(code: object, name: object, short: Optional[str] = None) -> str:
    """'15.456 Fin Eng': the number with the short name next to it (whichever exists)."""
    num = course_number(code, name)
    sh = clean_short(short) if short else short_name(code, name)
    if num and sh:
        return f"{num} {sh}"
    return num or sh or course_title(code, name)[:30] or "Course"


def clean_short(s: object) -> str:
    """A student's own short name: printable, at most MAX_SHORT characters."""
    s = re.sub(r"[^\w .&\-]", "", str(s or ""))
    return " ".join(s.split())[:MAX_SHORT]


def strip_course(title: str, course_title_text: str, number: str = "") -> str:
    """'Financial Engineering Project #3' in 'Financial Engineering' -> 'Project #3';
    'FIN 556 Final Exam' in FIN 556 -> 'Final Exam' (the label already says the course)."""
    t = str(title or "")
    for c in (str(number or ""), str(course_title_text or "")):
        if c and len(c) >= 4 and t.lower().startswith(c.lower()):
            rest = t[len(c):].strip(" :-–_")
            if len(rest) >= 3:
                t = rest
    return t


def speakable(short: str, title: str) -> str:
    """What a voice should say: 'Corp Fin', 'AAOF', 'Fin Eng'; the title when the short name
    has a vowel-less piece a voice would spell out ('FinMkts' -> 'Financial Markets')."""
    sh = str(short or "").strip()
    if not sh:
        return " ".join(str(title or "").split()[:4]) or "a course"
    if sh.isupper():
        return sh
    pieces = [p for p in re.sub(r"(?<=[a-z])(?=[A-Z])", " ", sh).split() if p]
    if all(re.search(r"[aeiouyAEIOUY]", p) or p.isupper() for p in pieces):
        return " ".join(pieces)
    t = " ".join(str(title or "").split())
    return t if 0 < len(t.split()) <= 4 else " ".join(pieces)
