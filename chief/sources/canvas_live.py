"""Live Canvas source: a READ-ONLY client for the Canvas LMS REST API.

It returns the same Canvas-shaped dicts as `DemoSource` (see `chief.sources.base`), so
live data goes through exactly the same normalizing code as the demo and eval data.

This runs on a PUBLIC server with tokens pasted by strangers, so the rules are strict:

- The Canvas base URL must be https, on the host allow-list (`CANVAS_ALLOWED_HOSTS`),
  and resolve only to public IPs (`chief.netguard.check_url`). Only "https://<host>" is
  kept; every path we request is built by this module from validated integer ids.
- The token is sent only as an `Authorization` header, only to that one host. It never
  appears in logs, exception messages, `repr()`, or `request_log`.
- Only GET requests. Redirects are never followed automatically: a redirect on an API
  call is an error. The one place redirects are followed by hand (downloading a
  syllabus file) re-checks every hop and drops the token as soon as the chain leaves the
  Canvas host.
- Hard caps on pages per listing, requests per plan (`reset_request_budget()` is called at
  the start of each plan), download size and PDF text.
- Responses are cached per session for CACHE_TTL_S; announcements and calendar events are
  cached by their window rounded to the hour, so plans made close together reuse them.
"""
from __future__ import annotations

import copy
import html
import io
import json
import os
import re
import time
import zipfile
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator, Optional
from urllib.parse import urljoin, urlsplit
from zoneinfo import ZoneInfo

import httpx
from pypdf import PdfReader

from chief import netguard
from chief.sources.base import SourceError, TokenRejected

DEFAULT_ALLOWED_HOSTS = ["canvas.mit.edu"]
DEFAULT_TIME_ZONE = "America/New_York"

MAX_TOKEN_LEN = 300
CONTEXT_CHUNK = 10                 # Canvas accepts at most 10 context_codes per request
OLD_TERM_DAYS = 21                 # hide courses whose term ended more than this long ago
DEFAULT_TERM_NAMES = {"", "default term"}  # Canvas's catch-all term (orientation, training...)
RETRY_DELAY_S = 2.0                # pause before the single retry on 429 / 5xx
MAX_REQUESTS_PER_PLAN = 300        # request budget, reset at the start of every plan
CACHE_TTL_S = 30 * 60              # cached Canvas responses are re-fetched after this
WINDOW_ROUND_S = 3600              # announcement / calendar cache key: window rounded to the hour
REQUEST_LOG_MAX = 1000             # entries kept in request_log (for the Trace tab)

SYLLABUS_MIN_VISIBLE_CHARS = 200   # below this, look for a syllabus file too
SYLLABUS_SCAN_CHARS = 20_000       # only this much HTML is scanned to measure it (regex cost)
PDF_MAX_BYTES = 8 * 1024 * 1024
PDF_MAX_PAGES = 30
PDF_MAX_CHARS = 60_000
PDF_MAX_HOPS = 3                   # redirects followed when downloading the PDF
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DOCX_MAX_XML_BYTES = 4 * 1024 * 1024  # uncompressed word/document.xml cap (zip bombs)
SYLLABUS_FILE_TRIES = 2            # syllabus files downloaded at most, per course
SYLLABUS_ITEM_FETCHES = 3          # module item lists fetched when Canvas leaves them out
_SYLLABUS_NAME = re.compile(r"syllab", re.IGNORECASE)
_GENERIC_TYPES = {"", "application/octet-stream", "binary/octet-stream"}

USER_AGENT = "semester-chief-of-staff (read-only Canvas client)"

MSG_REDIRECT = "Canvas redirected the request; check the Canvas URL."
MSG_TOKEN = "Canvas rejected the token (expired, revoked, or for a different school?)."
MSG_LIMIT = "Canvas request limit reached for this plan."
MSG_BAD_URL = ("Canvas URL not accepted: enter the address of your school's Canvas, "
               "like https://canvas.example.edu.")

# Plain ASCII host names only ("canvas.school.edu"). Anything else (a pasted token,
# backslashes, IPv6 literals...) is rejected before it can be echoed in an error message.
_HOSTNAME_RE = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+")
_QUOTES = "\"'“”‘’"   # straight and curly quotes around a pasted token
# A web address pasted into the token box: "https://...", "www....", "canvas.mit.edu/courses".
# Canvas tokens ("1234~AbCd...") always have a "~", so they never match.
_URL_LIKE = re.compile(r"(?:https?:|www\.|[a-z0-9-]+(?:\.[a-z0-9-]+)+(?:/|$))", re.I)


class RequestLimitReached(SourceError):
    """The per-plan request budget (`max_requests`) is used up."""


# --------------------------------------------------------------------------- helpers


def _env_list(name: str) -> list[str]:
    """Comma-separated environment variable -> list of non-empty, stripped values."""
    return [p.strip() for p in os.environ.get(name, "").split(",") if p.strip()]


def _clean_token(token: object) -> str:
    """Strip and validate a pasted token. Error messages never echo the token."""
    # Surrounding quotes (straight or curly, e.g. copied from a note) are not part of a token.
    t = token.strip().strip(_QUOTES).strip() if isinstance(token, str) else ""
    if not t:
        raise SourceError("The Canvas access token is missing.")
    # Printable ASCII without spaces (33..126). Canvas tokens look like "1234~AbCd...";
    # this also guarantees the value is safe to put in an HTTP header.
    if len(t) > MAX_TOKEN_LEN or not all(33 <= ord(ch) <= 126 for ch in t):
        raise SourceError(
            "That does not look like a Canvas access token: it should be one line of "
            "letters, digits and symbols, with no spaces."
        )
    if _URL_LIKE.match(t):
        raise SourceError("That looks like a web address; paste the access token instead.")
    return t


def _as_int(value: Any) -> Optional[int]:
    """int(value) for ints and ASCII digit strings; None otherwise (bools are rejected).
    str.isdigit() alone is not enough: "²" passes it but int("²") raises, and a
    5,000-digit string trips Python's int-conversion limit."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        s = value.strip()
        if s.isascii() and s.isdigit() and len(s) <= 18:
            return int(s)
    return None


def _course_id(value: Any) -> int:
    """Course ids go into URL paths, so only plain positive integers are accepted
    (this blocks things like "12/../../users/self")."""
    cid = _as_int(value)
    if cid is None or not 0 < cid < 10**18:
        raise SourceError("Invalid course id.")
    return cid


def _host_of(url: str) -> str:
    """Host name of a URL for messages and logs; "" if the URL cannot be parsed."""
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _checked_host(raw: str, allowed_hosts: list[str], resolve: bool) -> str:
    """Validate a Canvas base URL and return its lowercased host name.

    Raises SourceError. The message never echoes input that is not a plain host name,
    so a token pasted into the URL box does not end up in an error message or log."""
    host = _host_of(raw).rstrip(".")
    if not host or not _HOSTNAME_RE.fullmatch(host):
        raise SourceError(MSG_BAD_URL)
    reason = ""
    try:
        netguard.check_url(raw, allowed_hosts=allowed_hosts, resolve=resolve)
    except netguard.BlockedURL as exc:
        reason = str(exc)
    except ValueError:  # e.g. a non-numeric port: urlsplit(...).port raises
        reason = "the address is malformed."
    if reason:
        # Raised outside the except block so no original exception is chained.
        raise SourceError(f"Canvas URL not accepted: {reason}")
    return host


def _unique_course_ids(course_ids: list[Any]) -> list[int]:
    return list(dict.fromkeys(_course_id(c) for c in course_ids))


def _chunks(values: list[int], size: int) -> Iterator[list[int]]:
    for i in range(0, len(values), size):
        yield values[i:i + size]


def _parse_ts(ts: Any) -> Optional[datetime]:
    """Canvas ISO timestamp -> tz-aware datetime (naive values are taken as UTC)."""
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso_utc(dt: datetime) -> str:
    """Datetime -> '2026-12-01T05:00:00Z' (naive values are taken as UTC)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _valid_time_zone(name: str) -> str:
    try:
        ZoneInfo(name)
        return name
    except Exception:  # unknown name, or a value that is not a zone key at all
        return DEFAULT_TIME_ZONE


def _course_time_zone(value: Any) -> str:
    """A course's own IANA time zone, or "" (then the student's profile zone applies)."""
    name = str(value or "").strip()
    if not name or len(name) > 64:
        return ""
    try:
        ZoneInfo(name)
    except Exception:
        return ""
    return name


def _window_key(dt: datetime) -> int:
    """Cache-key form of a window bound: epoch seconds rounded down to the hour."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp()) // WINDOW_ROUND_S


def _visible_text(html_text: str) -> str:
    """Rough visible text of an HTML fragment (only used to measure its length).

    Only the first SYLLABUS_SCAN_CHARS are scanned: both regexes are quadratic on
    hostile input (thousands of unclosed "<script" or "<"), and a page that has no
    visible text in its first 20,000 characters is effectively empty anyway."""
    html_text = html_text[:SYLLABUS_SCAN_CHARS]
    no_code = re.sub(r"(?is)<(script|style)\b.*?</\1\s*>", " ", html_text)
    no_tags = re.sub(r"(?s)<[^>]*>", " ", no_code)
    return " ".join(html.unescape(no_tags).split())


def _one_line(text: Any, limit: int = 200) -> str:
    return " ".join(str(text).split())[:limit]


def _pdf_text(data: bytes) -> str:
    """Text of the first PDF_MAX_PAGES pages, capped at PDF_MAX_CHARS. Returns "" for
    anything that is not a readable PDF (scanned, encrypted, malformed...)."""
    if b"%PDF-" not in data[:1024]:
        return ""
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            return ""
        parts: list[str] = []
        total = 0
        for i in range(min(len(reader.pages), PDF_MAX_PAGES)):
            page_text = reader.pages[i].extract_text() or ""
            parts.append(page_text)
            total += len(page_text)
            if total >= PDF_MAX_CHARS:
                break
        return "\n".join(parts)[:PDF_MAX_CHARS].strip()
    except Exception:  # pypdf raises many types on hostile or broken files
        return ""


def _docx_text(data: bytes) -> str:
    """Visible text of a Word .docx (paragraphs on their own lines, table cells joined
    with " | "), capped at PDF_MAX_CHARS. No XML parser is used (regex only, so no
    entity tricks), and the uncompressed XML is capped while it is read (zip bombs).
    Returns "" for anything that is not a readable .docx."""
    if not data.startswith(b"PK"):
        return ""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > DOCX_MAX_XML_BYTES:
                return ""
            with z.open(info) as fh:
                raw = fh.read(DOCX_MAX_XML_BYTES + 1)
    except Exception:  # BadZipFile, KeyError, zlib errors, encrypted entries...
        return ""
    if len(raw) > DOCX_MAX_XML_BYTES:
        return ""
    xml = raw.decode("utf-8", "replace")
    # Every pattern below is linear: [^<]* / [^<>]* cannot run past the next tag, so hostile
    # input ("<w:tbl>" x 300k, "<" x 1M) cannot make the regex engine hold the server.
    xml = re.sub(r"<w:(instrText|delText)\b[^<>]*>[^<]*</w:\1>", "", xml)
    # Runs a reader never sees (w:vanish) are taken out and returned as hidden HTML below,
    # so the injection scan treats them as hidden text instead of showing them.
    hidden: list[str] = []
    runs = xml.split("</w:r>")
    for i, chunk in enumerate(runs[:-1]):
        at = max(chunk.rfind("<w:r>"), chunk.rfind("<w:r "))
        if at >= 0 and re.search(r'<w:vanish(?:\s+w:val="(?:1|true|on)")?\s*/>', chunk[at:]):
            hidden.append(re.sub(r"<[^<>]*>", "", chunk[at:]))
            runs[i] = chunk[:at]
    xml = "</w:r>".join(runs)
    out: list[str] = []
    depth = 0                                  # inside a table: cells joined with " | "
    # One capture group: the delimiters (<w:tbl ...> and </w:tbl>) are the odd items.
    # (<w:tblPr>, <w:tblGrid> and <w:tblStyle> are table properties, not tables.)
    for i, part in enumerate(re.split(r"(<w:tbl(?:\s[^<>]*)?>|</w:tbl>)", xml)):
        if i % 2:
            if part == "</w:tbl>":
                depth = max(0, depth - 1)
                out.append("\n")
            else:
                depth += 1
            continue
        if depth:
            part = part.replace("</w:p>", " ").replace("</w:tc>", " | ").replace("</w:tr>", "\n")
        out.append(part)
    xml = "".join(out)
    xml = re.sub(r"</w:p>|<w:br\b[^<>]*/>|<w:cr\b[^<>]*/>", "\n", xml)
    xml = re.sub(r"<w:tab\b[^<>]*/>", " ", xml)
    text = html.unescape(re.sub(r"<[^<>]*>", "", xml))
    lines = (re.sub(r"[ \t]+", " ", line).strip(" |") for line in text.splitlines())
    visible = "\n".join(line for line in lines if line)[:PDF_MAX_CHARS].strip()
    secret = " ".join(" ".join(html.unescape(h).split()) for h in hidden).strip()[:2000]
    if secret:
        visible += f'\n<span style="display:none">{html.escape(secret)}</span>'
    return visible


def _syllabus_file_kind(f: dict[str, Any]) -> Optional[str]:
    """"pdf", "docx" or None (anything else, e.g. legacy .doc) for a Canvas file object.
    The parsers check the bytes again, so a wrong label only costs one download."""
    ctype = str(f.get("content-type") or f.get("content_type") or "").split(";")[0].strip().lower()
    name = str(f.get("display_name") or f.get("filename") or "").strip().lower()
    if ctype == "application/pdf" or (ctype in _GENERIC_TYPES and name.endswith(".pdf")):
        return "pdf"
    if ctype == DOCX_TYPE or (ctype in _GENERIC_TYPES and name.endswith(".docx")):
        return "docx"
    return None


# --------------------------------------------------------------------------- source


class CanvasSource:
    """Read-only live Canvas source implementing the `Source` protocol."""

    kind = "canvas"

    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        allowed_hosts: list[str] | None = None,
        transport: httpx.BaseTransport | None = None,
        max_pages: int = 10,
        max_requests: int = MAX_REQUESTS_PER_PLAN,
        timeout: float = 15.0,
        resolve_dns: bool = True,
        cache_ttl: float = CACHE_TTL_S,
    ) -> None:
        if allowed_hosts is None:
            allowed_hosts = _env_list("CANVAS_ALLOWED_HOSTS") or list(DEFAULT_ALLOWED_HOSTS)
        self.allowed_hosts: list[str] = list(allowed_hosts)
        self.resolve_dns = resolve_dns

        raw = base_url.strip() if isinstance(base_url, str) else ""
        if raw and "://" not in raw:
            raw = "https://" + raw  # people often paste just "canvas.school.edu"
        # Keep only scheme + host: any path, query or fragment the user pasted is dropped.
        self.host: str = _checked_host(raw, self.allowed_hosts, resolve_dns)
        self.base_url = f"https://{self.host}"
        self._api = self.base_url + "/api/v1"

        # Name-mangled and excluded from __repr__; only _request() reads it.
        self.__token = _clean_token(token)

        self.max_pages = max(1, int(max_pages))
        self.max_requests = max(1, int(max_requests))
        self.hidden_courses: list[str] = []  # names hidden by courses() (no real term)
        self.timeout = float(timeout)
        self.retry_delay = RETRY_DELAY_S
        # Patch this (src.sleep = lambda s: None) to make retries instant in tests.
        self.sleep: Callable[[float], None] = time.sleep

        # For the UI trace: {"method", "path" (no query string), "status", "ms"}.
        # status is None when no response arrived (network error).
        self.request_log: list[dict[str, Any]] = []
        self._request_count = 0
        self.cache_ttl = float(cache_ttl)
        self._cache: dict[tuple[Any, ...], tuple[float, Any]] = {}

        # trust_env=False: ignore proxy env vars and ~/.netrc on the server.
        # No Authorization header at client level: it is added per request, only for
        # the Canvas host, so it can never leak to another host.
        self._client = httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(self.timeout),
            follow_redirects=False,
            trust_env=False,
            headers={"User-Agent": USER_AGENT},
        )

    def __repr__(self) -> str:
        return f"CanvasSource(host={self.host!r}, requests={self._request_count})"

    __str__ = __repr__

    def close(self) -> None:
        self._client.close()

    def reset_request_budget(self) -> None:
        """Start a new per-plan request budget (call once at the start of each plan).
        Cached responses stay cached, so a new plan only fetches what is stale."""
        self._request_count = 0
        if len(self.request_log) > REQUEST_LOG_MAX:
            del self.request_log[:-REQUEST_LOG_MAX]

    def __enter__(self) -> "CanvasSource":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # ----------------------------------------------------------------- HTTP plumbing

    def _request(
        self,
        url: str,
        *,
        params: Optional[list[tuple[str, str]]] = None,
        send_token: bool,
        accept: str = "application/json",
        stream: bool = False,
    ) -> httpx.Response:
        """Send one GET, retrying once on 429 / 5xx. Never follows redirects.

        Status codes are NOT interpreted here (callers do that). Raises SourceError on
        network errors and RequestLimitReached when the request budget is used up.
        A streamed response must be closed by the caller."""
        for attempt in (1, 2):
            if self._request_count >= self.max_requests:
                raise RequestLimitReached(MSG_LIMIT)
            self._request_count += 1

            headers = {"Accept": accept}
            if send_token:
                headers["Authorization"] = f"Bearer {self.__token}"
            if stream:
                headers["Accept-Encoding"] = "identity"  # keeps the size cap honest
            started = time.monotonic()
            failure = ""
            transient = False
            try:
                request = self._client.build_request("GET", url, params=params, headers=headers)
                resp = self._client.send(request, stream=stream, follow_redirects=False)
            except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError) as exc:
                failure, transient = type(exc).__name__, True
            except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
                failure = type(exc).__name__
            finally:
                # Bearer auth needs no cookies; never carry any between requests or hosts.
                self._client.cookies.clear()
            if failure and transient and attempt == 1:
                self._log(url, None, started)
                self.sleep(self.retry_delay)      # a network blip: one retry, like a 5xx
                continue
            if failure:
                self._log(url, None, started)
                # The message names the host and error type only: no path, no query.
                # It is raised outside the except block, so the original exception (which
                # holds the request and its Authorization header) is not chained to it.
                raise SourceError(
                    f"Could not reach {_host_of(url) or 'Canvas'} ({failure}). "
                    "Check the connection and try again."
                )

            self._log(str(request.url), resp.status_code, started)
            if attempt == 1 and (resp.status_code == 429 or resp.status_code >= 500):
                resp.close()
                self.sleep(self.retry_delay)
                continue
            return resp
        raise AssertionError("unreachable")

    def _log(self, url: str, status: Optional[int], started: float) -> None:
        try:
            path = urlsplit(url).path or "/"
        except ValueError:
            path = "/"
        host = _host_of(url)
        if host != self.host:
            path = f"{host}{path}"  # file-storage hop during a PDF download
        self.request_log.append({
            "method": "GET",
            "path": path[:200],
            "status": status,
            "ms": int((time.monotonic() - started) * 1000),
        })

    @staticmethod
    def _is_permission_denial(resp: httpx.Response) -> bool:
        """Canvas answers 401 both for a bad token and for "user not authorized to
        perform that action" (e.g. a student listing course files). Tell them apart."""
        if "www-authenticate" in resp.headers:
            return False  # Canvas sets this when the token itself is invalid
        try:
            body = resp.json()
        except ValueError:
            return False
        if not isinstance(body, dict):
            return False
        if str(body.get("status", "")).lower() == "unauthorized":
            return True
        errors = body.get("errors")
        if isinstance(errors, list):
            for err in errors:
                if isinstance(err, dict) and "not authorized" in str(err.get("message", "")).lower():
                    return True
        return False

    def _check_status(self, resp: httpx.Response, *, what: str, missing_ok: bool) -> bool:
        """True if the API response carries data. False if it should count as empty
        (403 / 404 / permission-401 on a per-course resource). Raises SourceError
        for everything else."""
        code = resp.status_code
        if 200 <= code < 300:
            return True
        if 300 <= code < 400:
            raise SourceError(MSG_REDIRECT)
        if code == 401:
            if missing_ok and self._is_permission_denial(resp):
                return False
            raise TokenRejected(MSG_TOKEN)
        if code in (403, 404):
            if missing_ok:
                return False
            raise SourceError(f"Canvas refused access to {what} (HTTP {code}).")
        if code == 429 or code >= 500:
            raise SourceError(f"Canvas is busy or unavailable (HTTP {code}) while loading {what}; try again in a minute.")
        raise SourceError(f"Canvas returned HTTP {code} while loading {what}.")

    @staticmethod
    def _json(resp: httpx.Response, *, what: str) -> Any:
        text = resp.text
        if text.startswith("while(1);"):  # Canvas's anti-JSON-hijacking prefix
            text = text[len("while(1);"):]
        try:
            return json.loads(text)
        except ValueError:
            raise SourceError(f"Canvas sent something that is not JSON while loading {what}; check the Canvas URL.") from None

    def _api_object(self, path: str, params: Optional[list[tuple[str, str]]], *, what: str, missing_ok: bool) -> Optional[dict[str, Any]]:
        """GET one JSON object from the API. None when missing_ok and it is not there."""
        resp = self._request(self._api + path, params=params, send_token=True)
        if not self._check_status(resp, what=what, missing_ok=missing_ok):
            return None
        data = self._json(resp, what=what)
        if not isinstance(data, dict):
            raise SourceError(f"Canvas sent an unexpected response while loading {what}.")
        return data

    def _api_list(self, path: str, params: list[tuple[str, str]], *, what: str, missing_ok: bool) -> list[dict[str, Any]]:
        """GET a paginated JSON list, following same-host Link rel="next" up to max_pages."""
        return self._api_pages(path, params, what=what, missing_ok=missing_ok)[0]

    def _api_pages(self, path: str, params: list[tuple[str, str]], *, what: str,
                   missing_ok: bool) -> tuple[list[dict[str, Any]], bool]:
        """_api_list, plus True when the FIRST page was refused (403 / 404 / permission-401
        with missing_ok), so a caller can tell "may not list this" from "empty"."""
        url: Optional[str] = self._api + path
        query: Optional[list[tuple[str, str]]] = params
        out: list[dict[str, Any]] = []
        pages = 0
        while url and pages < self.max_pages:
            resp = self._request(url, params=query, send_token=True)
            pages += 1
            if not self._check_status(resp, what=what, missing_ok=missing_ok):
                return out, pages == 1
            data = self._json(resp, what=what)
            if not isinstance(data, list):
                raise SourceError(f"Canvas sent an unexpected response while loading {what}.")
            out.extend(row for row in data if isinstance(row, dict))
            url = self._next_link(resp, url)
            query = None  # the next link already carries its own query string
        return out, False

    def _is_canvas_url(self, url: str) -> bool:
        """True only if BOTH urllib and httpx (which sends the request) read the URL as
        https on the Canvas host, default port, no user info. Unparseable -> False."""
        try:
            p = urlsplit(url)
            u = httpx.URL(url)
            return (
                p.scheme == "https"
                and (p.hostname or "").lower() == self.host
                and p.port in (None, 443)
                and not p.username
                and not p.password
                and u.scheme == "https"
                and u.host == self.host
                and u.port in (None, 443)
                and not u.userinfo
            )
        except Exception:  # ValueError (bad port, bad IPv6 literal) or httpx.InvalidURL
            return False

    def _next_link(self, resp: httpx.Response, current: str) -> Optional[str]:
        """The rel="next" URL, but only if it stays on the Canvas host's API."""
        try:
            nxt = resp.links.get("next", {}).get("url")
            if not nxt:
                return None
            nxt = urljoin(current, nxt)
            # httpx normalizes "/api/v1/../../x" to "/x": check the path it will request.
            path = httpx.URL(nxt).path
        except Exception:  # malformed Link header or URL
            return None
        if not self._is_canvas_url(nxt) or not path.startswith("/api/v1/"):
            return None
        return nxt

    def forget_live(self) -> None:
        """Drop cached assignments, announcements and calendar events, so the next plan reads
        them again (about one request per course). Courses, the profile and syllabi (with
        their downloaded files) stay cached."""
        for key in [k for k in self._cache if k and k[0] in ("assignments", "announcements", "calendar_events")]:
            self._cache.pop(key, None)

    def _cached(self, key: tuple[Any, ...], compute: Callable[[], Any]) -> Any:
        """Compute once per CACHE_TTL_S; hand out copies so callers cannot alter the cache."""
        now = time.monotonic()
        hit = self._cache.get(key)
        if hit is None or now - hit[0] > self.cache_ttl:
            self._cache[key] = (now, compute())
            # Drop expired entries (old announcement / calendar windows pile up otherwise).
            for k in [k for k, (t, _) in self._cache.items() if now - t > self.cache_ttl]:
                self._cache.pop(k, None)
        return copy.deepcopy(self._cache[key][1])

    # ----------------------------------------------------------------- Source protocol

    def profile(self) -> dict[str, Any]:
        def load() -> dict[str, Any]:
            d = self._api_object("/users/self/profile", None, what="your Canvas profile", missing_ok=False)
            if d is None:  # cannot happen with missing_ok=False; keeps type checkers happy
                raise SourceError("Canvas did not return your profile.")
            return {
                "id": d.get("id") if d.get("id") is not None else "",
                "name": str(d.get("name") or ""),
                "primary_email": str(d.get("primary_email") or ""),
                "time_zone": _valid_time_zone(str(d.get("time_zone") or DEFAULT_TIME_ZONE)),
            }
        return self._cached(("profile",), load)

    def courses(self) -> list[dict[str, Any]]:
        def load() -> list[dict[str, Any]]:
            params = [
                ("enrollment_state", "active"),
                ("enrollment_type", "student"),
                ("include[]", "term"),
                ("include[]", "teachers"),   # who teaches it (chat), in the same request
                ("per_page", "100"),
            ]
            rows = self._api_list("/courses", params, what="your course list", missing_ok=False)
            excluded = {i for i in (_as_int(v) for v in _env_list("CANVAS_EXCLUDE_COURSE_IDS")) if i is not None}
            cutoff = datetime.now(timezone.utc) - timedelta(days=OLD_TERM_DAYS)
            out: list[dict[str, Any]] = []
            seen: set[int] = set()
            outside: list[tuple[dict[str, Any], str]] = []  # (row, name) with no real term

            def in_real_term(c: dict[str, Any]) -> bool:
                term = c.get("term") if isinstance(c.get("term"), dict) else {}
                return str(term.get("name") or "").strip().lower() not in DEFAULT_TERM_NAMES

            for c in rows:
                if c.get("access_restricted_by_date"):
                    continue  # Canvas returns only {id, access_restricted_by_date} for these
                cid = _as_int(c.get("id"))
                name = str(c.get("name") or "").strip()
                if cid is None or cid <= 0 or not name or cid in excluded or cid in seen:
                    continue
                term = c.get("term") if isinstance(c.get("term"), dict) else {}
                term_end = _parse_ts(term.get("end_at"))
                if term_end is not None and term_end < cutoff:
                    continue  # last semester's course still marked "active"
                seen.add(cid)
                row = {"id": cid, "name": name, "course_code": str(c.get("course_code") or "")}
                tz = _course_time_zone(c.get("time_zone"))
                if tz:  # the course's own zone (syllabus times are read in it); else the profile's
                    row["time_zone"] = tz
                # Canvas always includes the requesting student's own enrollment(s) in a course
                # row's "enrollments" (no extra include[] needed): course_section_id tells us
                # which section is actually theirs, so a recitation/lecture event for a section
                # the student is not in can be filtered out (a course-level calendar query
                # returns one child event per section, not just the student's own).
                enrollments = c.get("enrollments") if isinstance(c.get("enrollments"), list) else []
                sids = sorted({sid for sid in (_as_int(e.get("course_section_id")) for e in enrollments
                                               if isinstance(e, dict)) if sid is not None})
                if sids:
                    row["section_ids"] = sids
                teachers = [_one_line(str(t.get("display_name") or ""), 80) for t in (c.get("teachers") or [])
                            if isinstance(t, dict)]
                if any(teachers):   # display names only: Canvas's teacher entries carry no email here
                    row["teachers"] = [t for t in teachers if t][:6]
                if in_real_term(c):
                    out.append(row)
                else:
                    outside.append((row, name))
            # Orientation and training "courses" (e.g. immigration eCourses) sit in Canvas's
            # catch-all Default Term. Hide them, but only when real-term courses exist, so a
            # school that puts everything in the Default Term still sees its courses.
            if out:
                self.hidden_courses = [_one_line(name, 80) for _row, name in outside]
            else:
                out = [row for row, _name in outside]
                self.hidden_courses = []
            return out
        return self._cached(("courses",), load)

    def assignments(self, course_id: int) -> list[dict[str, Any]]:
        cid = _course_id(course_id)
        params = [("include[]", "submission"), ("order_by", "due_at"), ("per_page", "100")]
        return self._cached(
            ("assignments", cid),
            lambda: self._api_list(f"/courses/{cid}/assignments", params,
                                   what=f"assignments for course {cid}", missing_ok=True),
        )

    def syllabus(self, course_id: int) -> str:
        cid = _course_id(course_id)

        def load() -> str:
            d = self._api_object(f"/courses/{cid}", [("include[]", "syllabus_body")],
                                 what=f"the syllabus of course {cid}", missing_ok=True)
            if d is None:
                return ""  # course not visible to this student
            body = str(d.get("syllabus_body") or "")
            if len(_visible_text(body)) >= SYLLABUS_MIN_VISIBLE_CHARS:
                return body
            # Short or empty syllabus page: many instructors upload a PDF or Word file instead.
            try:
                found = self._syllabus_file(cid)
            except RequestLimitReached:
                raise
            except SourceError:
                found = None  # the file is a best-effort extra; never fail the syllabus over it
            if not found:
                return body
            name, text = found
            return body + f"\n\n[From syllabus file: {name}]\n" + text

        return self._cached(("syllabus", cid), load)

    def _syllabus_file(self, cid: int) -> Optional[tuple[str, str]]:
        """(display name, text) of the course's syllabus file (PDF or .docx), or None.

        The course's Files are searched first. Students are often refused that listing
        (403), so the File items of its Modules are used then: that is where most
        instructors post the syllabus. At most SYLLABUS_FILE_TRIES files are downloaded."""
        what = f"the files of course {cid}"
        resp = self._request(f"{self._api}/courses/{cid}/files",
                             params=[("search_term", "syllabus"), ("per_page", "20")], send_token=True)
        if self._check_status(resp, what=what, missing_ok=True):
            files = self._json(resp, what=what)
            listed = [f for f in (files if isinstance(files, list) else [])
                      if isinstance(f, dict) and _SYLLABUS_NAME.search(str(f.get("display_name") or f.get("filename") or ""))]
            # Nothing named "syllabus" in Files: it may still be a module item titled "Syllabus".
            candidates: Iterator[dict[str, Any]] = iter(listed) if listed else self._syllabus_module_files(cid)
        else:
            candidates = self._syllabus_module_files(cid)
        tries = 0
        for f in candidates:
            kind = _syllabus_file_kind(f)
            size = _as_int(f.get("size"))
            url = f.get("url")
            if kind is None or not isinstance(url, str) or not url:
                continue
            if size is not None and size > PDF_MAX_BYTES:
                continue
            tries += 1
            data = self._download(url)
            text = (_pdf_text(data) if kind == "pdf" else _docx_text(data)) if data else ""
            if text:
                return _one_line(f.get("display_name") or f.get("filename") or f"syllabus.{kind}"), text
            if tries >= SYLLABUS_FILE_TRIES:
                return None
        return None

    def _syllabus_module_files(self, cid: int) -> Iterator[dict[str, Any]]:
        """Canvas file objects for the course's module File items that look like the
        syllabus: titled "syllabus" first, then files inside a module named "syllabus".
        File details are fetched lazily, only for the files actually tried."""
        modules = self._api_list(f"/courses/{cid}/modules", [("include[]", "items"), ("per_page", "100")],
                                 what=f"the modules of course {cid}", missing_ok=True)
        titled: list[int] = []
        in_module: list[int] = []
        fetched = 0
        for m in modules:
            items = m.get("items")
            if not isinstance(items, list):
                # Canvas leaves "items" out of big modules: fetch a few of them.
                mid = _as_int(m.get("id"))
                if mid is None or mid <= 0 or fetched >= SYLLABUS_ITEM_FETCHES:
                    continue
                fetched += 1
                items = self._api_list(f"/courses/{cid}/modules/{mid}/items", [("per_page", "100")],
                                       what=f"the module items of course {cid}", missing_ok=True)
            module_named = bool(_SYLLABUS_NAME.search(str(m.get("name") or "")))
            for it in items:
                if not isinstance(it, dict) or it.get("type") != "File":
                    continue
                fid = _as_int(it.get("content_id"))
                if fid is None or fid <= 0:
                    continue
                if _SYLLABUS_NAME.search(str(it.get("title") or "")):
                    titled.append(fid)
                elif module_named:
                    in_module.append(fid)
        seen: set[int] = set()
        for fid in titled + in_module:
            if fid in seen:
                continue
            if len(seen) >= SYLLABUS_FILE_TRIES + 2:   # a big "Syllabus" module: a few lookups, not all
                return
            seen.add(fid)
            info = self._api_object(f"/courses/{cid}/files/{fid}", None,
                                    what=f"a file of course {cid}", missing_ok=True)
            if info:
                yield info

    def files(self, course_id: int) -> Optional[list[dict[str, Any]]]:
        """Every file of a course (Canvas file objects, paginated; not cached), or None when
        this account may not list them: students often get 403 on /courses/:id/files
        (chief.sync then reads the File items of the course's modules instead)."""
        cid = _course_id(course_id)
        rows, denied = self._api_pages(f"/courses/{cid}/files", [("per_page", "100")],
                                       what=f"the files of course {cid}", missing_ok=True)
        return None if denied else rows

    MODULE_ITEMS_MAX = 400               # module items kept per course (chat: "where are the slides?")
    MODULE_FETCHES = 6                   # big modules whose items are fetched one by one, per course

    def modules(self, course_id: int) -> Optional[list[dict[str, Any]]]:
        """The course's module items as [{module, title, type, url}] (read-only; cached like every
        other Canvas read, CACHE_TTL_S), or None when this account may not list them. `url` is the
        item's Canvas page, kept only when it is on this Canvas host. Used by the chat to point to
        slides and readings."""
        cid = _course_id(course_id)

        def load() -> Optional[list[dict[str, Any]]]:
            mods, denied = self._api_pages(f"/courses/{cid}/modules", [("include[]", "items"), ("per_page", "100")],
                                           what=f"the modules of course {cid}", missing_ok=True)
            if denied:
                return None
            out: list[dict[str, Any]] = []
            fetched = 0
            for m in mods:
                items = m.get("items")
                if not isinstance(items, list):          # Canvas leaves "items" out of big modules
                    mid = _as_int(m.get("id"))
                    if mid is None or mid <= 0 or fetched >= self.MODULE_FETCHES:
                        continue
                    fetched += 1
                    items = self._api_list(f"/courses/{cid}/modules/{mid}/items", [("per_page", "100")],
                                           what=f"the module items of course {cid}", missing_ok=True)
                for it in items:
                    if not isinstance(it, dict) or it.get("type") == "SubHeader" or not it.get("title"):
                        continue
                    url = it.get("html_url")
                    ok = (isinstance(url, str) and urlsplit(url).scheme == "https"
                          and urlsplit(url).hostname == self.host)
                    out.append({"module": str(m.get("name") or "")[:120], "title": str(it.get("title"))[:200],
                                "type": str(it.get("type") or "")[:20], "url": url if ok else None})
                    if len(out) >= self.MODULE_ITEMS_MAX:
                        return out
            return out

        return self._cached(("modules", cid), load)

    def download_file(self, url: str, sink: Any, *, max_bytes: int, max_seconds: Optional[float] = None) -> bool:
        """Stream a Canvas file into `sink` (a binary file object) under the same rules as
        the syllabus PDF: token only on the Canvas host, every other hop SSRF-checked, size
        cap enforced while reading. False (sink possibly partly written) on any refusal."""
        return self._download(url, max_bytes=max_bytes, sink=sink, max_seconds=max_seconds) is not None

    def _download(self, url: str, *, max_bytes: Optional[int] = None, sink: Any = None,
                  max_seconds: Optional[float] = None) -> Optional[bytes]:
        """Download a Canvas file, following at most PDF_MAX_HOPS redirects by hand.

        The first hop goes to the Canvas host with the token. Canvas then redirects to
        file storage on another host: every such hop is SSRF-checked and fetched WITHOUT
        the token, and the token is never sent again for the rest of the chain.
        With `sink`, the body is written there and b"" is returned on success."""
        try:
            current = urljoin(self.base_url + "/", url)
        except ValueError:  # e.g. "https://[oops/x"
            return None
        token_allowed = True
        for _hop in range(PDF_MAX_HOPS + 1):
            on_canvas = self._is_canvas_url(current)
            if not on_canvas:
                token_allowed = False
                try:
                    netguard.check_url(current, allowed_hosts=None, resolve=self.resolve_dns)
                    # The host that passed the check must be the host httpx connects to.
                    if httpx.URL(current).host != _host_of(current):
                        return None
                except Exception:  # BlockedURL, malformed port / IPv6 literal, InvalidURL
                    return None
            resp = self._request(current, send_token=on_canvas and token_allowed,
                                 accept="application/pdf, */*", stream=True)
            try:
                if 300 <= resp.status_code < 400:
                    location = resp.headers.get("location")
                    if not location:
                        return None
                    try:
                        current = urljoin(current, location)
                    except ValueError:
                        return None
                    continue
                if resp.status_code != 200:
                    return None
                return self._read_capped(resp, max_bytes=max_bytes, sink=sink, max_seconds=max_seconds)
            finally:
                resp.close()
        return None  # too many redirects

    def _read_capped(self, resp: httpx.Response, *, max_bytes: Optional[int] = None, sink: Any = None,
                     max_seconds: Optional[float] = None) -> Optional[bytes]:
        """Read a streamed body; None if it is over `max_bytes` (default PDF_MAX_BYTES) or
        takes too long. With `sink`, chunks are written there (not kept in memory) and b""
        is returned."""
        if max_bytes is None:
            max_bytes = PDF_MAX_BYTES  # read at call time (tests patch the module constant)
        encoding = resp.headers.get("content-encoding", "").strip().lower()
        if encoding not in ("", "identity"):
            # We asked for identity. A compressed body is refused: decoding even one
            # network chunk of a gzip bomb could expand far past the size cap.
            return None
        declared = resp.headers.get("content-length", "").strip()
        if declared.isascii() and declared.isdigit() and (len(declared) > 12 or int(declared) > max_bytes):
            return None
        # Also stops slow-drip servers.
        deadline = time.monotonic() + (max_seconds if max_seconds is not None else 2 * self.timeout)
        buf = bytearray()
        received = 0
        try:
            # Identity encoding was enforced above, so iter_bytes() decodes nothing and
            # the cap counts the bytes actually received.
            for chunk in resp.iter_bytes():
                received += len(chunk)
                if received > max_bytes or time.monotonic() > deadline:
                    return None
                if sink is not None:
                    sink.write(chunk)
                else:
                    buf.extend(chunk)
        except (httpx.HTTPError, OSError):
            return None
        return bytes(buf)

    def announcements(self, course_ids: list[int], start: datetime, end: datetime) -> list[dict[str, Any]]:
        ids = _unique_course_ids(course_ids)
        start_s, end_s = _iso_utc(start), _iso_utc(end)

        def load() -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for chunk in _chunks(ids, CONTEXT_CHUNK):
                params = [("context_codes[]", f"course_{c}") for c in chunk]
                params += [("start_date", start_s), ("end_date", end_s), ("per_page", "50")]
                out.extend(self._api_list("/announcements", params, what="announcements", missing_ok=True))
            return out

        return self._cached(("announcements", tuple(ids), _window_key(start), _window_key(end)), load)

    def calendar_events(self, course_ids: list[int], start: datetime, end: datetime) -> list[dict[str, Any]]:
        ids = _unique_course_ids(course_ids)
        start_s, end_s = _iso_utc(start), _iso_utc(end)

        def load() -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for chunk in _chunks(ids, CONTEXT_CHUNK):
                params = [("type", "event")]
                params += [("context_codes[]", f"course_{c}") for c in chunk]
                params += [("start_date", start_s), ("end_date", end_s), ("per_page", "100")]
                out.extend(self._api_list("/calendar_events", params, what="calendar events", missing_ok=True))
            return out

        return self._cached(("calendar_events", tuple(ids), _window_key(start), _window_key(end)), load)

    def personal_ics(self) -> Optional[str]:
        return None  # a personal calendar link is a separate source, not part of Canvas
