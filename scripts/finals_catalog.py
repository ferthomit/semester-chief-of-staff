"""Rebuild chief/data/finals_<term>.json: which MIT subjects have a final exam in exam week.

The Registrar's public Subject Listing (no login) marks a subject whose final is scheduled by the
Registrar with "+final" at the end of its schedule line ("The class has a final exam", help page).
The schedule itself (dates and rooms, finalexams.mit.edu) is behind Touchstone: the app never
fetches it; the student pastes their own rows (chief/finals.py).

Run once a term, by hand (about 200 polite GET requests to student.mit.edu/catalog, public pages):

    python scripts/finals_catalog.py                 # Fall archive -> chief/data/finals_fall2026.json
    python scripts/finals_catalog.py --check         # parse a saved copy only (no network)

Half-term subjects that end before November (H1) hold their final in the last week of class,
during class time, outside exam week: they are listed apart ("h1_final"), never as exam-week finals.
"""
from __future__ import annotations

import argparse
import json
import re
import ssl
import sys
import time
import urllib.request
from datetime import date
from pathlib import Path

BASE = "https://student.mit.edu/catalog/archive/fall/"
TERM = "Fall 2026"
OUT = Path(__file__).resolve().parent.parent / "chief" / "data" / "finals_fall2026.json"
SUBJECT = re.compile(r"^[0-9A-Z]{1,4}\.[0-9A-Z]{1,5}$")
_EARLY_END = re.compile(r"\bEnds\s+(?:Sep|Oct)\w*\.?\s+\d{1,2}\b")


def get(url: str) -> str:
    # student.mit.edu still offers a small Diffie-Hellman key, which Python's default security level
    # refuses; level 1 accepts it. The certificate and host name are still verified.
    ctx = ssl.create_default_context()
    ctx.set_ciphers("DEFAULT:@SECLEVEL=1")
    req = urllib.request.Request(url, headers={"User-Agent": "semester-chief-of-staff catalog reader (once a term)"})
    with urllib.request.urlopen(req, timeout=30, context=ctx) as r:
        return r.read().decode("utf-8", errors="replace")


def blocks(page: str):
    """(subject, block html) for every subject anchor on a department page."""
    marks = [(m.start(), m.group(1)) for m in re.finditer(r'<a name="([^"]+)"\s*></a>', page)]
    for i, (pos, name) in enumerate(marks):
        end = marks[i + 1][0] if i + 1 < len(marks) else len(page)
        blk = page[pos:end]
        cut = blk.find("<!--end-->")
        yield name.strip().upper(), (blk[:cut] if cut >= 0 else blk)


def parse(pages: list[str]) -> dict:
    final, h1_final, no_final = set(), set(), set()
    for page in pages:
        for subj, blk in blocks(page):
            if not SUBJECT.match(subj):
                continue
            if "+final" in blk:
                text = re.sub(r"<[^>]+>", " ", blk)
                (h1_final if _EARLY_END.search(text) else final).add(subj)
            else:
                no_final.add(subj)
    no_final -= final | h1_final
    return {"final": sorted(final), "h1_final": sorted(h1_final), "no_final": sorted(no_final)}


def crawl() -> list[str]:
    index = get(BASE + "index.cgi")
    firsts = sorted(set(re.findall(r'href="(m[0-9A-Za-z]+a\.html)"', index)))
    pages, seen = [], set()
    for first in firsts:
        todo = [first]
        while todo:
            name = todo.pop(0)
            if name in seen:
                continue
            seen.add(name)
            page = get(BASE + name)
            pages.append(page)
            stem = name[:-6]                     # "m15a.html" -> "m15"
            for more in re.findall(rf'href="({re.escape(stem)}[a-z]\.html)"', page):
                if more not in seen:
                    todo.append(more)
            time.sleep(0.3)
    print(f"read {len(pages)} pages", file=sys.stderr)
    return pages


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="re-parse the saved pages in --cache (no network)")
    ap.add_argument("--cache", default="", help="folder to save (or, with --check, read) the raw pages")
    args = ap.parse_args()
    cache = Path(args.cache) if args.cache else None
    if args.check:
        if cache is None:
            ap.error("--check needs --cache")
        pages = [p.read_text() for p in sorted(cache.glob("*.html"))]
    else:
        pages = crawl()
        if cache is not None:
            cache.mkdir(parents=True, exist_ok=True)
            for i, p in enumerate(pages):
                (cache / f"{i:03d}.html").write_text(p)
    data = parse(pages)
    if len(data["final"]) < 50:
        print(f"only {len(data['final'])} subjects with a final: the catalog format changed? Not written.", file=sys.stderr)
        return 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "term": TERM,
        "source": BASE,
        "retrieved": date.today().isoformat(),
        "meaning": "final: the Registrar schedules a final in exam week ('+final' in the public Subject Listing); "
                   "h1_final: a first-half subject, final in its last week of class; no_final: listed without '+final'.",
        **data,
    }, indent=0, sort_keys=False) + "\n")
    print(f"{OUT}: {len(data['final'])} exam-week finals, {len(data['h1_final'])} H1 finals, "
          f"{len(data['no_final'])} without", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
