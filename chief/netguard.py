"""Outbound-request guards (SSRF protection).

The app fetches two kinds of user-supplied URLs: a Canvas base URL and a calendar
(ICS) link. Without guards, a visitor could point them at internal addresses
(cloud metadata at 169.254.169.254, localhost admin ports, the private network) and
use our server as a proxy. Every outbound URL goes through `check_url` first, and
again after every redirect.
"""
from __future__ import annotations

import fnmatch
import ipaddress
import re
import socket
from urllib.parse import urlsplit


class BlockedURL(ValueError):
    """The URL is not allowed. The message is safe to show to the user."""


_HOSTNAME_RE = re.compile(r"^(?=.{1,253}$)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")


def _is_ip_literal(host: str) -> bool:
    """True for anything a resolver could treat as an IP: dotted, IPv6, and the legacy
    decimal/octal/hex forms (e.g. 2130706433, 0x7f.1, 017700000001)."""
    h = host.strip("[]")
    try:
        ipaddress.ip_address(h)
        return True
    except ValueError:
        pass
    return bool(re.fullmatch(r"(0x[0-9a-f]+|\d+)(\.(0x[0-9a-f]+|\d+)){0,3}", h))


def _is_public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return not (
        addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast
        or addr.is_reserved or addr.is_unspecified
        or (isinstance(addr, ipaddress.IPv4Address) and addr in ipaddress.ip_network("100.64.0.0/10"))
    )


def resolve_public(host: str) -> list[str]:
    """Resolve `host` and require every address to be public. Returns the addresses."""
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise BlockedURL(f"Could not resolve host {host!r}.")
    ips = sorted({i[4][0] for i in infos})
    if not ips:
        raise BlockedURL(f"Could not resolve host {host!r}.")
    for ip in ips:
        if not _is_public_ip(ip):
            raise BlockedURL(f"Host {host!r} points to a private or internal address; refusing to connect.")
    return ips


def host_allowed(host: str, allowed: list[str]) -> bool:
    """`allowed` holds hostnames or shell-style patterns like '*.instructure.com'."""
    host = host.lower().rstrip(".")
    return any(fnmatch.fnmatch(host, pat.lower().strip()) for pat in allowed if pat.strip())


def check_url(url: str, *, allowed_hosts: list[str] | None = None, resolve: bool = True) -> str:
    """Return the normalized URL if it is https, has no credentials, uses the default
    port, matches `allowed_hosts` (when given) and resolves only to public IPs.
    Raises BlockedURL otherwise."""
    if not isinstance(url, str) or len(url) > 2048:
        raise BlockedURL("URL is missing or too long.")
    url = url.strip()
    if url.lower().startswith("webcal://"):
        url = "https://" + url[len("webcal://"):]
    try:
        parts = urlsplit(url)
        port = parts.port            # raises ValueError on a malformed port
        host = (parts.hostname or "").lower().rstrip(".")
    except ValueError:
        raise BlockedURL("That link is malformed.")
    if parts.scheme != "https":
        raise BlockedURL("Only https:// links are allowed.")
    if parts.username or parts.password:
        raise BlockedURL("Links with embedded usernames or passwords are not allowed.")
    if not host:
        raise BlockedURL("The link has no host name.")
    if port not in (None, 443):
        raise BlockedURL("Only the default https port (443) is allowed.")
    if _is_ip_literal(host):
        raise BlockedURL("Use a host name, not a raw IP address.")
    if not _HOSTNAME_RE.match(host):
        # Plain ASCII host names only (no IDN tricks, backslashes, or text pasted by
        # mistake, which we must not echo back: it might be a token).
        raise BlockedURL("That link's host name is not valid.")
    if allowed_hosts is not None and not host_allowed(host, allowed_hosts):
        raise BlockedURL(f"Host {host!r} is not on this app's allow-list ({', '.join(allowed_hosts)}).")
    if resolve:
        resolve_public(host)
    return url
