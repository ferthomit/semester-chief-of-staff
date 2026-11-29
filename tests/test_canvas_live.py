"""Tests for the live Canvas client. No real network: every request goes to an
httpx.MockTransport that plays a fictional Canvas at canvas.example.edu."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Callable

import httpx
import pytest

from chief import netguard
from chief.sources.base import Source, SourceError
from chief.sources.canvas_live import MSG_LIMIT, MSG_REDIRECT, MSG_TOKEN, CanvasSource

HOST = "canvas.example.edu"
API = f"https://{HOST}/api/v1"
TOKEN = "4242~FAKEtokenForTestsOnly0123456789abcdef"

Handler = Callable[[httpx.Request], httpx.Response]


class FakeCanvas:
    """Routes (host, path) -> handler; records every request it sees."""

    def __init__(self, routes: dict[tuple[str, str], Handler]):
        self.routes = routes
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        handler = self.routes.get((request.url.host, request.url.path))
        if handler is None:
            return httpx.Response(404, json={"errors": [{"message": "The specified resource does not exist."}]})
        return handler(request)

    def paths(self) -> list[str]:
        return [f"{r.url.host}{r.url.path}" for r in self.requests]


def make_source(fake: FakeCanvas, **kw) -> CanvasSource:
    kw.setdefault("allowed_hosts", [HOST])
    kw.setdefault("resolve_dns", False)
    src = CanvasSource(f"https://{HOST}", TOKEN, transport=httpx.MockTransport(fake), **kw)
    src.sleep = lambda seconds: None  # no real waiting on retries
    return src


def ok(payload, headers: dict[str, str] | None = None) -> Handler:
    return lambda request: httpx.Response(200, json=payload, headers=headers)


def make_pdf(text: str) -> bytes:
    """A minimal, valid one-page PDF showing `text` in Helvetica (xref offsets computed)."""
    content = f"BT /F1 14 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_at}\n".encode()
    out += b"%%EOF\n"
    return bytes(out)


# ----------------------------------------------------------------- construction


def test_implements_source_protocol():
    src = make_source(FakeCanvas({}))
    assert isinstance(src, Source)
    assert src.kind == "canvas"
    assert src.personal_ics() is None


@pytest.mark.parametrize("base_url", [
    "https://evil.example",
    "http://canvas.example.edu",
    "https://canvas.example.edu:8443",
    "https://user:pw@canvas.example.edu",
    "ftp://canvas.example.edu",
    "",
    # malformed input must raise SourceError, never a bare ValueError
    "https://canvas.example.edu:abc",
    "canvas.example.edu:abc",
    "https://[::1",
    "https://[canvas.example.edu]",
    "https://canvas.example.edu\\.evil.example",
])
def test_rejects_bad_base_urls(base_url):
    with pytest.raises(SourceError):
        CanvasSource(base_url, TOKEN, allowed_hosts=[HOST], resolve_dns=False,
                     transport=httpx.MockTransport(FakeCanvas({})))


def test_base_url_keeps_only_scheme_and_host():
    src = CanvasSource("https://canvas.example.edu/courses/12?x=1", TOKEN, allowed_hosts=[HOST],
                       resolve_dns=False, transport=httpx.MockTransport(FakeCanvas({})))
    assert src.base_url == "https://canvas.example.edu"
    bare = CanvasSource("canvas.example.edu", TOKEN, allowed_hosts=[HOST], resolve_dns=False,
                        transport=httpx.MockTransport(FakeCanvas({})))
    assert bare.base_url == "https://canvas.example.edu"


def test_allowed_hosts_from_env(monkeypatch):
    monkeypatch.setenv("CANVAS_ALLOWED_HOSTS", "canvas.example.edu, *.instructure.example")
    t = httpx.MockTransport(FakeCanvas({}))
    CanvasSource("https://canvas.example.edu", TOKEN, resolve_dns=False, transport=t)
    CanvasSource("https://school.instructure.example", TOKEN, resolve_dns=False, transport=t)
    with pytest.raises(SourceError):
        CanvasSource("https://other.example.edu", TOKEN, resolve_dns=False, transport=t)


def test_default_allow_list_rejects_other_hosts(monkeypatch):
    monkeypatch.delenv("CANVAS_ALLOWED_HOSTS", raising=False)
    with pytest.raises(SourceError):
        CanvasSource("https://canvas.example.edu", TOKEN, resolve_dns=False,
                     transport=httpx.MockTransport(FakeCanvas({})))


def test_base_url_resolving_to_private_ip_is_rejected(monkeypatch):
    def fake_resolve(host):
        raise netguard.BlockedURL(f"Host {host!r} points to a private or internal address; refusing to connect.")
    monkeypatch.setattr(netguard, "resolve_public", fake_resolve)
    with pytest.raises(SourceError):
        CanvasSource("https://canvas.example.edu", TOKEN, allowed_hosts=[HOST], resolve_dns=True,
                     transport=httpx.MockTransport(FakeCanvas({})))


@pytest.mark.parametrize("bad", ["", "   ", "abc def", "tok\nen", "a" * 301, "töken"])
def test_bad_tokens_rejected_without_echo(bad):
    with pytest.raises(SourceError) as info:
        CanvasSource(f"https://{HOST}", bad, allowed_hosts=[HOST], resolve_dns=False,
                     transport=httpx.MockTransport(FakeCanvas({})))
    if bad.strip():
        assert bad.strip() not in str(info.value)


def test_token_is_stripped_and_sent_as_bearer():
    seen = []

    def profile(request):
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json={"id": 1, "name": "Ada Example"})

    fake = FakeCanvas({(HOST, "/api/v1/users/self/profile"): profile})
    src = CanvasSource(f"https://{HOST}", f"  {TOKEN}\n", allowed_hosts=[HOST], resolve_dns=False,
                       transport=httpx.MockTransport(fake))
    src.profile()
    assert seen == [f"Bearer {TOKEN}"]
    assert fake.requests[0].method == "GET"
    assert fake.requests[0].headers["accept"] == "application/json"


# ----------------------------------------------------------------- token hygiene


def test_401_message_does_not_contain_token():
    fake = FakeCanvas({(HOST, "/api/v1/users/self/profile"): lambda r: httpx.Response(
        401, json={"errors": [{"message": "Invalid access token."}]},
        headers={"WWW-Authenticate": 'Bearer realm="canvas-lms"'})})
    src = make_source(fake)
    with pytest.raises(SourceError) as info:
        src.profile()
    assert str(info.value) == MSG_TOKEN
    assert TOKEN not in str(info.value) and TOKEN not in repr(info.value)


def test_token_absent_from_repr_str_and_request_log():
    fake = FakeCanvas({
        (HOST, "/api/v1/users/self/profile"): ok({"id": 1, "name": "Ada Example"}),
        (HOST, "/api/v1/courses"): ok([]),
    })
    src = make_source(fake)
    src.profile()
    src.courses()
    assert TOKEN not in repr(src)
    assert TOKEN not in str(src)
    assert TOKEN not in json.dumps(src.request_log)
    assert "4242~" not in repr(src)
    for entry in src.request_log:
        assert set(entry) == {"method", "path", "status", "ms"}
        assert "?" not in entry["path"]
    assert [e["path"] for e in src.request_log] == ["/api/v1/users/self/profile", "/api/v1/courses"]


def test_network_error_message_has_no_url_query():
    def boom(request):
        raise httpx.ConnectError("connection refused", request=request)

    src = make_source(FakeCanvas({(HOST, "/api/v1/courses"): boom}))
    with pytest.raises(SourceError) as info:
        src.courses()
    msg = str(info.value)
    assert "?" not in msg and "per_page" not in msg and "enrollment" not in msg
    assert TOKEN not in msg
    # The original exception (whose .request holds the Authorization header) is not
    # chained at all, not even as a hidden __context__.
    assert info.value.__context__ is None and info.value.__cause__ is None
    assert src.request_log[-1]["status"] is None


@pytest.mark.parametrize("pasted", [TOKEN, f"https://{TOKEN}", f"{TOKEN}/courses"])
def test_token_pasted_in_url_box_is_not_echoed(pasted):
    for hosts in ([HOST], ["*"]):
        with pytest.raises(SourceError) as info:
            CanvasSource(pasted, "other-value", allowed_hosts=hosts, resolve_dns=False,
                         transport=httpx.MockTransport(FakeCanvas({})))
        assert TOKEN.lower() not in str(info.value).lower()
        assert info.value.__context__ is None


# ----------------------------------------------------------------- HTTP behavior


def test_api_redirect_is_an_error():
    fake = FakeCanvas({(HOST, "/api/v1/users/self/profile"): lambda r: httpx.Response(
        302, headers={"Location": "https://login.example.edu/login"})})
    src = make_source(fake)
    with pytest.raises(SourceError) as info:
        src.profile()
    assert str(info.value) == MSG_REDIRECT
    assert fake.paths() == [f"{HOST}/api/v1/users/self/profile"]  # redirect not followed


def test_retries_once_on_429_then_succeeds():
    calls = []

    def flaky(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, json={"errors": [{"message": "Rate Limit Exceeded"}]})
        return httpx.Response(200, json={"id": 1, "name": "Ada Example"})

    src = make_source(FakeCanvas({(HOST, "/api/v1/users/self/profile"): flaky}))
    sleeps = []
    src.sleep = sleeps.append
    assert src.profile()["name"] == "Ada Example"
    assert len(calls) == 2 and len(sleeps) == 1


def test_5xx_twice_raises():
    src = make_source(FakeCanvas({(HOST, "/api/v1/users/self/profile"): lambda r: httpx.Response(503)}))
    with pytest.raises(SourceError) as info:
        src.profile()
    assert "503" in str(info.value)
    assert len(src.request_log) == 2


def test_profile_403_is_an_error():
    src = make_source(FakeCanvas({(HOST, "/api/v1/users/self/profile"): lambda r: httpx.Response(403)}))
    with pytest.raises(SourceError):
        src.profile()


def test_request_cap_raises():
    fake = FakeCanvas({
        (HOST, "/api/v1/courses/1/assignments"): ok([]),
        (HOST, "/api/v1/courses/2/assignments"): ok([]),
        (HOST, "/api/v1/courses/3/assignments"): ok([]),
    })
    src = make_source(fake, max_requests=2)
    src.assignments(1)
    src.assignments(2)
    with pytest.raises(SourceError) as info:
        src.assignments(3)
    assert str(info.value) == MSG_LIMIT
    assert len(fake.requests) == 2


# ----------------------------------------------------------------- pagination


def test_pagination_follows_same_host_next_link():
    def page1(request):
        assert request.url.params.get("per_page") == "100"
        assert request.url.params.get("include[]") == "submission"
        return httpx.Response(200, json=[{"id": 1}, {"id": 2}], headers={
            "Link": f'<{API}/courses/7/assignments?page=2&per_page=100>; rel="next", '
                    f'<{API}/courses/7/assignments?page=1&per_page=100>; rel="first"'})

    def router(request):
        return page1(request) if request.url.params.get("page") != "2" else httpx.Response(200, json=[{"id": 3}])

    fake = FakeCanvas({(HOST, "/api/v1/courses/7/assignments"): router})
    src = make_source(fake)
    rows = src.assignments(7)
    assert [r["id"] for r in rows] == [1, 2, 3]
    assert len(fake.requests) == 2
    assert all("?" not in e["path"] for e in src.request_log)


def test_cross_host_next_link_is_not_followed():
    fake = FakeCanvas({
        (HOST, "/api/v1/courses/7/assignments"): lambda r: httpx.Response(200, json=[{"id": 1}], headers={
            "Link": '<https://evil.example/api/v1/courses/7/assignments?page=2>; rel="next"'}),
        ("evil.example", "/api/v1/courses/7/assignments"): lambda r: pytest.fail("followed a cross-host link"),
    })
    src = make_source(fake)
    assert [r["id"] for r in src.assignments(7)] == [1]
    assert fake.paths() == [f"{HOST}/api/v1/courses/7/assignments"]


def test_pagination_stops_at_max_pages():
    def endless(request):
        n = int(request.url.params.get("page", "1"))
        return httpx.Response(200, json=[{"id": n}], headers={
            "Link": f'<{API}/courses/7/assignments?page={n + 1}>; rel="next"'})

    fake = FakeCanvas({(HOST, "/api/v1/courses/7/assignments"): endless})
    src = make_source(fake, max_pages=3)
    assert [r["id"] for r in src.assignments(7)] == [1, 2, 3]
    assert len(fake.requests) == 3


@pytest.mark.parametrize("link", [
    f"<https://{HOST}:abc/api/v1/courses/7/assignments?page=2>",   # non-numeric port
    "<https://[oops/api/v1/courses/7/assignments?page=2>",          # broken IPv6 literal
    f"<https://{HOST}/api/v1/../../login?page=2>",                 # leaves /api/v1/ once normalized
    f"<https://{HOST}:8443/api/v1/courses/7/assignments?page=2>",  # other port
    f"<https://u:p@{HOST}/api/v1/courses/7/assignments?page=2>",   # user info
])
def test_odd_next_links_are_ignored_not_crashing(link):
    fake = FakeCanvas({(HOST, "/api/v1/courses/7/assignments"): lambda r: httpx.Response(
        200, json=[{"id": 1}], headers={"Link": f'{link}; rel="next"'})})
    src = make_source(fake)
    assert [r["id"] for r in src.assignments(7)] == [1]
    assert len(fake.requests) == 1


# ----------------------------------------------------------------- methods


def test_profile_parsing_and_cache():
    fake = FakeCanvas({(HOST, "/api/v1/users/self/profile"): ok({
        "id": 501, "name": "Ada Example", "primary_email": "ada@example.edu",
        "time_zone": "America/Chicago", "login_id": "ada"})})
    src = make_source(fake)
    p = src.profile()
    assert p == {"id": 501, "name": "Ada Example", "primary_email": "ada@example.edu",
                 "time_zone": "America/Chicago"}
    p["name"] = "changed"
    assert src.profile()["name"] == "Ada Example"  # cache is not mutated by callers
    assert len(fake.requests) == 1


def test_profile_missing_fields_get_defaults():
    src = make_source(FakeCanvas({(HOST, "/api/v1/users/self/profile"): ok({"name": None})}))
    assert src.profile() == {"id": "", "name": "", "primary_email": "", "time_zone": "America/New_York"}


def test_course_filtering(monkeypatch):
    monkeypatch.setenv("CANVAS_EXCLUDE_COURSE_IDS", "15, 99")
    future = {"end_at": "2099-05-20T04:00:00Z"}
    rows = [
        {"id": 11, "name": "Intro to Examples", "course_code": "EX.101", "term": future},
        {"id": 12, "name": "Last Year Seminar", "course_code": "EX.050", "term": {"end_at": "2020-12-20T05:00:00Z"}},
        {"id": 13, "access_restricted_by_date": True},
        {"id": 14, "name": "", "course_code": "EX.000", "term": future},
        {"id": 15, "name": "Excluded Club", "course_code": "CLUB", "term": future},
        {"id": 16, "name": "No Term Course", "course_code": "EX.202"},
        {"id": 17, "name": "Open-ended Term", "course_code": "EX.303", "term": {"end_at": None}},
    ]

    def handler(request):
        params = request.url.params
        assert params.get("enrollment_state") == "active"
        assert params.get("enrollment_type") == "student"
        assert params.get("include[]") == "term"
        assert params.get("per_page") == "100"
        return httpx.Response(200, json=rows)

    src = make_source(FakeCanvas({(HOST, "/api/v1/courses"): handler}))
    assert src.courses() == [
        {"id": 11, "name": "Intro to Examples", "course_code": "EX.101"},
        {"id": 16, "name": "No Term Course", "course_code": "EX.202"},
        {"id": 17, "name": "Open-ended Term", "course_code": "EX.303"},
    ]


def test_per_course_404_is_empty():
    src = make_source(FakeCanvas({}))  # every route 404s
    assert src.assignments(7) == []
    assert src.syllabus(7) == ""


def test_course_id_must_be_a_plain_integer():
    fake = FakeCanvas({})
    src = make_source(fake)
    for bad in ["7/../../users/self", "-1", 0, True, "abc", None,
                "²", "١٢", "9" * 5000, 10**30]:
        with pytest.raises(SourceError):
            src.assignments(bad)
    assert fake.requests == []


def test_iso_dates_convert_local_times_to_utc():
    """start/end may be tz-aware in the student's zone; Canvas gets UTC 'Z' strings.
    Nov 1 2026 is the US fall-back day: 1:30 AM happens twice (EDT, then EST)."""
    from zoneinfo import ZoneInfo
    ny = ZoneInfo("America/New_York")
    seen = []

    def handler(request):
        seen.append(request.url.params)
        return httpx.Response(200, json=[])

    src = make_source(FakeCanvas({(HOST, "/api/v1/calendar_events"): handler}))
    src.calendar_events([5], datetime(2026, 11, 1, 1, 30, fold=1, tzinfo=ny),
                        datetime(2026, 12, 1, 0, 0, tzinfo=ny))
    assert seen[0].get("start_date") == "2026-11-01T06:30:00Z"  # 1:30 EST = UTC-5
    assert seen[0].get("end_date") == "2026-12-01T05:00:00Z"


def test_announcements_chunked_by_ten():
    seen = []

    def handler(request):
        seen.append(request.url.params)
        return httpx.Response(200, json=[{"id": len(seen), "title": "Fictional notice"}])

    src = make_source(FakeCanvas({(HOST, "/api/v1/announcements"): handler}))
    start = datetime(2026, 11, 23, tzinfo=timezone.utc)
    end = datetime(2026, 12, 7, tzinfo=timezone.utc)
    rows = src.announcements(list(range(1, 13)), start, end)
    assert len(rows) == 2 and len(seen) == 2
    assert seen[0].get_list("context_codes[]") == [f"course_{i}" for i in range(1, 11)]
    assert seen[1].get_list("context_codes[]") == ["course_11", "course_12"]
    assert seen[0].get("start_date") == "2026-11-23T00:00:00Z"
    assert seen[0].get("end_date") == "2026-12-07T00:00:00Z"
    assert seen[0].get("per_page") == "50"
    assert src.announcements([], start, end) == []


def test_calendar_events_params():
    seen = []

    def handler(request):
        seen.append(request.url.params)
        return httpx.Response(200, json=[{"id": 9, "title": "Guest talk", "start_at": "2026-12-02T20:00:00Z"}])

    src = make_source(FakeCanvas({(HOST, "/api/v1/calendar_events"): handler}))
    rows = src.calendar_events([5, 6], datetime(2026, 12, 1, tzinfo=timezone.utc),
                               datetime(2026, 12, 8, tzinfo=timezone.utc))
    assert rows[0]["id"] == 9
    assert seen[0].get("type") == "event"
    assert seen[0].get_list("context_codes[]") == ["course_5", "course_6"]
    assert seen[0].get("per_page") == "100"


# ----------------------------------------------------------------- syllabus


LONG_BODY = "<p>" + "Weekly problem sets are due on Fridays. " * 10 + "</p>"
PDF_TEXT = "Midterm exam on December 9 in Hall B"


def syllabus_routes(pdf: bytes, download: Handler, files_handler: Handler | None = None) -> dict:
    files = [
        {"id": 76, "display_name": "Reading list.docx", "content-type": "application/msword",
         "size": 1000, "url": f"https://{HOST}/files/76/download?download_frd=1&verifier=v76"},
        {"id": 77, "display_name": "Course Syllabus.pdf", "content-type": "application/pdf",
         "size": len(pdf), "url": f"https://{HOST}/files/77/download?download_frd=1&verifier=v77"},
    ]
    return {
        (HOST, "/api/v1/courses/7"): ok({"id": 7, "syllabus_body": "<p>See the PDF.</p>"}),
        (HOST, "/api/v1/courses/7/files"): files_handler or ok(files),
        (HOST, "/files/77/download"): download,
    }


def test_syllabus_pdf_via_cross_host_redirect_drops_token():
    pdf = make_pdf(PDF_TEXT)
    auth_seen: dict[str, str | None] = {}

    def canvas_download(request):
        auth_seen["canvas"] = request.headers.get("authorization")
        return httpx.Response(302, headers={"Location": "https://files.example.com/blob/77/syllabus.pdf?sig=s3cret"})

    def storage(request):
        auth_seen["storage"] = request.headers.get("authorization")
        assert "authorization" not in request.headers, "token leaked to the file-storage host"
        return httpx.Response(200, content=pdf, headers={"Content-Type": "application/pdf"})

    routes = syllabus_routes(pdf, canvas_download)
    routes[("files.example.com", "/blob/77/syllabus.pdf")] = storage
    fake = FakeCanvas(routes)
    src = make_source(fake)

    text = src.syllabus(7)
    assert text.startswith("<p>See the PDF.</p>")
    assert "\n\n[From syllabus file: Course Syllabus.pdf]\n" in text
    assert "Midterm exam on December 9" in text
    assert auth_seen == {"canvas": f"Bearer {TOKEN}", "storage": None}
    assert "files.example.com/blob/77/syllabus.pdf" in [e["path"] for e in src.request_log]
    assert "sig=" not in json.dumps(src.request_log)
    # cached: a second call makes no new request
    n = len(fake.requests)
    assert src.syllabus(7) == text and len(fake.requests) == n


def test_syllabus_pdf_redirect_to_internal_host_is_blocked(monkeypatch):
    resolved = []

    def fake_resolve(host):
        resolved.append(host)
        if host == "internal.example.com":
            raise netguard.BlockedURL(f"Host {host!r} points to a private or internal address; refusing to connect.")
        return ["93.184.216.34"]

    monkeypatch.setattr(netguard, "resolve_public", fake_resolve)
    pdf = make_pdf(PDF_TEXT)
    routes = syllabus_routes(pdf, lambda r: httpx.Response(
        302, headers={"Location": "https://internal.example.com/latest/meta-data/"}))
    routes[("internal.example.com", "/latest/meta-data/")] = lambda r: pytest.fail("contacted a blocked host")
    fake = FakeCanvas(routes)
    src = make_source(fake, resolve_dns=True)
    assert src.syllabus(7) == "<p>See the PDF.</p>"
    assert "internal.example.com" in resolved


def test_syllabus_pdf_redirect_to_plain_http_is_not_followed():
    pdf = make_pdf(PDF_TEXT)
    routes = syllabus_routes(pdf, lambda r: httpx.Response(
        302, headers={"Location": "http://files.example.com/blob/77.pdf"}))
    fake = FakeCanvas(routes)
    src = make_source(fake)
    assert src.syllabus(7) == "<p>See the PDF.</p>"
    assert all(r.url.host == HOST for r in fake.requests)


def test_syllabus_pdf_over_size_cap_is_skipped(monkeypatch):
    import chief.sources.canvas_live as canvas_live
    monkeypatch.setattr(canvas_live, "PDF_MAX_BYTES", 100)
    pdf = make_pdf(PDF_TEXT)  # a few hundred bytes, listed with its true size
    routes = syllabus_routes(pdf, lambda r: httpx.Response(200, content=pdf))
    src = make_source(FakeCanvas(routes))
    assert src.syllabus(7) == "<p>See the PDF.</p>"


@pytest.mark.parametrize("location", ["https://[oops/x", "https://files.example.com:abc/x"])
def test_syllabus_pdf_malformed_redirect_is_skipped(location):
    pdf = make_pdf(PDF_TEXT)
    routes = syllabus_routes(pdf, lambda r: httpx.Response(302, headers={"Location": location}))
    src = make_source(FakeCanvas(routes))
    assert src.syllabus(7) == "<p>See the PDF.</p>"


def test_syllabus_pdf_malformed_file_url_is_skipped():
    pdf = make_pdf(PDF_TEXT)
    routes = syllabus_routes(pdf, lambda r: pytest.fail("should not download"))
    routes[(HOST, "/api/v1/courses/7/files")] = ok([
        {"id": 78, "display_name": "Syllabus.pdf", "content-type": "application/pdf",
         "size": 100, "url": "https://[oops/files/78/download"}])
    src = make_source(FakeCanvas(routes))
    assert src.syllabus(7) == "<p>See the PDF.</p>"


def test_syllabus_pdf_compressed_body_is_refused():
    import gzip
    pdf = make_pdf(PDF_TEXT)
    routes = syllabus_routes(pdf, lambda r: httpx.Response(
        200, content=gzip.compress(pdf), headers={"Content-Encoding": "gzip"}))
    fake = FakeCanvas(routes)
    src = make_source(fake)
    assert src.syllabus(7) == "<p>See the PDF.</p>"
    download = [r for r in fake.requests if r.url.path == "/files/77/download"][0]
    assert download.headers["accept-encoding"] == "identity"


def test_hostile_syllabus_html_does_not_hang():
    # Thousands of unclosed "<script" tags made the visible-text regex quadratic
    # (minutes of CPU for a few hundred KB). Only a bounded prefix is scanned now.
    body = "<script>" * 50_000
    fake = FakeCanvas({(HOST, "/api/v1/courses/7"): ok({"id": 7, "syllabus_body": body})})
    src = make_source(fake)
    assert src.syllabus(7) == body  # short visible text -> PDF lookup (404 here) -> body


def test_long_syllabus_body_skips_pdf_lookup():
    fake = FakeCanvas({(HOST, "/api/v1/courses/7"): ok({"id": 7, "syllabus_body": LONG_BODY})})
    src = make_source(fake)
    assert src.syllabus(7) == LONG_BODY
    assert fake.paths() == [f"{HOST}/api/v1/courses/7"]


def test_null_syllabus_body_returns_empty_string():
    src = make_source(FakeCanvas({(HOST, "/api/v1/courses/7"): ok({"id": 7, "syllabus_body": None})}))
    assert src.syllabus(7) == ""


@pytest.mark.parametrize("denial", [
    lambda r: httpx.Response(403, json={"errors": [{"message": "forbidden"}]}),
    lambda r: httpx.Response(401, json={"status": "unauthorized",
                                        "errors": [{"message": "user not authorized to perform that action"}]}),
])
def test_files_listing_denied_is_tolerated(denial):
    routes = syllabus_routes(b"", lambda r: pytest.fail("should not download"), files_handler=denial)
    src = make_source(FakeCanvas(routes))
    assert src.syllabus(7) == "<p>See the PDF.</p>"


# ---------------------------------------------------------------- syllabus in Modules / Word

def make_docx(body_xml: str) -> bytes:
    """A minimal .docx: only word/document.xml matters to the reader."""
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml",
                   '<?xml version="1.0"?><w:document xmlns:w="x"><w:body>' + body_xml + "</w:body></w:document>")
    return buf.getvalue()


def para(text: str) -> str:
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
FORBIDDEN = lambda r: httpx.Response(403, json={"errors": [{"message": "forbidden"}]})  # noqa: E731


def module_routes(modules, files: dict[int, dict], downloads: dict[str, Handler]) -> dict:
    routes = {
        (HOST, "/api/v1/courses/7"): ok({"id": 7, "syllabus_body": "<p>See Modules.</p>"}),
        (HOST, "/api/v1/courses/7/files"): FORBIDDEN,
        (HOST, "/api/v1/courses/7/modules"): ok(modules),
    }
    for fid, info in files.items():
        routes[(HOST, f"/api/v1/courses/7/files/{fid}")] = ok(info)
    for path, handler in downloads.items():
        routes[(HOST, path)] = handler
    return routes


def file_info(fid: int, name: str, ctype: str, size: int = 500) -> dict:
    return {"id": fid, "display_name": name, "content-type": ctype, "size": size,
            "url": f"https://{HOST}/files/{fid}/download?download_frd=1&verifier=v{fid}"}


def test_syllabus_pdf_found_in_modules_when_files_are_forbidden():
    pdf = make_pdf(PDF_TEXT)
    modules = [{"id": 1, "name": "Welcome", "items": [
        {"type": "Page", "title": "Syllabus overview page"},
        {"type": "File", "title": "Welcome slides.pdf", "content_id": 90},
        {"type": "File", "title": "syllabus-15.999-2026v2.pdf", "content_id": 91},
    ]}]
    fake = FakeCanvas(module_routes(modules, {91: file_info(91, "syllabus-15.999-2026v2.pdf", "application/pdf")},
                                    {"/files/91/download": lambda r: httpx.Response(200, content=pdf)}))
    src = make_source(fake)
    text = src.syllabus(7)
    assert "[From syllabus file: syllabus-15.999-2026v2.pdf]" in text and "Midterm exam on December 9" in text
    assert f"{HOST}/api/v1/courses/7/files/90" not in fake.paths()  # not titled syllabus: never fetched


def test_syllabus_docx_in_a_module_named_syllabus():
    docx = make_docx(para("Course outline") + para("Final exam: Dec 14, 9 AM")
                     + "<w:tbl><w:tr><w:tc>" + para("Session 5") + "</w:tc><w:tc>" + para("Dec 2")
                     + "</w:tc><w:tc>" + para("Case: Acme &amp; Co") + "</w:tc></w:tr></w:tbl>")
    modules = [{"id": 2, "name": "15.999 Fall 2026 Syllabus", "items": [
        {"type": "File", "title": "Course outline.docx", "content_id": 92}]}]
    fake = FakeCanvas(module_routes(modules, {92: file_info(92, "Course outline.docx", DOCX_TYPE)},
                                    {"/files/92/download": lambda r: httpx.Response(200, content=docx)}))
    text = make_source(fake).syllabus(7)
    assert "[From syllabus file: Course outline.docx]" in text
    assert "Final exam: Dec 14, 9 AM" in text
    assert "Session 5 | Dec 2 | Case: Acme & Co" in text  # one table row stays on one line


def test_titled_syllabus_file_is_tried_before_other_files_in_a_syllabus_module():
    pdf = make_pdf(PDF_TEXT)
    modules = [
        {"id": 1, "name": "Syllabus", "items": [{"type": "File", "title": "Reading packet.pdf", "content_id": 93}]},
        {"id": 2, "name": "Week 1", "items": [{"type": "File", "title": "Syllabus.pdf", "content_id": 94}]},
    ]
    fake = FakeCanvas(module_routes(modules, {93: file_info(93, "Reading packet.pdf", "application/pdf"),
                                              94: file_info(94, "Syllabus.pdf", "application/pdf")},
                                    {"/files/94/download": lambda r: httpx.Response(200, content=pdf),
                                     "/files/93/download": lambda r: pytest.fail("tried the packet first")}))
    assert "[From syllabus file: Syllabus.pdf]" in make_source(fake).syllabus(7)


def test_legacy_doc_syllabus_is_skipped_without_download():
    modules = [{"id": 1, "name": "Welcome", "items": [{"type": "File", "title": "Syllabus.doc", "content_id": 95}]}]
    fake = FakeCanvas(module_routes(modules, {95: file_info(95, "Syllabus.doc", "application/msword")},
                                    {"/files/95/download": lambda r: pytest.fail("downloaded a .doc")}))
    assert make_source(fake).syllabus(7) == "<p>See Modules.</p>"


def test_files_listing_only_downloads_files_named_syllabus():
    pdf = make_pdf(PDF_TEXT)
    routes = syllabus_routes(pdf, lambda r: httpx.Response(200, content=pdf))
    routes[(HOST, "/files/76/download")] = lambda r: pytest.fail("downloaded the reading list")
    routes[(HOST, "/api/v1/courses/7/files")] = ok([
        {"id": 76, "display_name": "Reading list.pdf", "content-type": "application/pdf", "size": 100,
         "url": f"https://{HOST}/files/76/download"},
        {"id": 77, "display_name": "Course Syllabus.pdf", "content-type": "application/pdf", "size": len(pdf),
         "url": f"https://{HOST}/files/77/download?download_frd=1&verifier=v77"},
    ])
    assert "Midterm exam on December 9" in make_source(FakeCanvas(routes)).syllabus(7)


def test_at_most_two_syllabus_files_are_downloaded():
    modules = [{"id": 1, "name": "Welcome", "items": [
        {"type": "File", "title": f"Syllabus v{i}.pdf", "content_id": 100 + i} for i in range(4)]}]
    files = {100 + i: file_info(100 + i, f"Syllabus v{i}.pdf", "application/pdf") for i in range(4)}
    downloads = {f"/files/{100 + i}/download": (lambda r: httpx.Response(200, content=b"not a pdf")) for i in range(4)}
    fake = FakeCanvas(module_routes(modules, files, downloads))
    assert make_source(fake).syllabus(7) == "<p>See Modules.</p>"
    assert sum(r.url.path.startswith("/files/") for r in fake.requests) == 2


def test_modules_without_inline_items_fetch_a_few_item_lists_only():
    modules = [{"id": i, "name": f"Week {i}"} for i in range(1, 8)]  # Canvas left "items" out
    fake = FakeCanvas(module_routes(modules, {}, {}))
    assert make_source(fake).syllabus(7) == "<p>See Modules.</p>"
    item_lists = [p for p in fake.paths() if "/items" in p]
    assert len(item_lists) == 3


def test_docx_reader_is_bounded_and_skips_field_codes_and_deleted_text(monkeypatch):
    import chief.sources.canvas_live as canvas_live
    body = ('<w:p><w:r><w:instrText>HYPERLINK "https://evil.example"</w:instrText></w:r>'
            '<w:r><w:delText>Exam moved to Jan 1</w:delText></w:r><w:r><w:t>Exam Dec 9</w:t></w:r></w:p>')
    assert canvas_live._docx_text(make_docx(body)) == "Exam Dec 9"
    assert canvas_live._docx_text(b"PK not really a zip") == ""
    assert canvas_live._docx_text(make_pdf(PDF_TEXT)) == ""
    monkeypatch.setattr(canvas_live, "DOCX_MAX_XML_BYTES", 200)
    assert canvas_live._docx_text(make_docx(para("x" * 1000))) == ""  # compresses small, expands past the cap


def test_default_term_courses_are_hidden_when_real_terms_exist():
    fall = {"id": 5, "name": "Fall 2026", "end_at": "2099-12-20T05:00:00Z"}
    default = {"id": 1, "name": "Default Term", "end_at": None}
    rows = [
        {"id": 21, "name": "Corporate Finance", "course_code": "15.999", "term": fall},
        {"id": 22, "name": "F-1 Immigration Orientation", "course_code": "ISO: eCourses", "term": default},
        {"id": 23, "name": "Library Training", "course_code": "LIB", "term": {"name": ""}},
    ]
    src = make_source(FakeCanvas({(HOST, "/api/v1/courses"): ok(rows)}))
    assert [c["id"] for c in src.courses()] == [21]
    assert src.hidden_courses == ["F-1 Immigration Orientation", "Library Training"]


def test_all_default_term_courses_are_kept():
    default = {"id": 1, "name": "Default Term"}
    rows = [{"id": 31, "name": "Course A", "course_code": "A", "term": default},
            {"id": 32, "name": "Course B", "course_code": "B", "term": default}]
    src = make_source(FakeCanvas({(HOST, "/api/v1/courses"): ok(rows)}))
    assert [c["id"] for c in src.courses()] == [31, 32]
    assert src.hidden_courses == []
