"""Measure an unauthenticated HTTPS round trip on the dashboard's worker."""

from __future__ import annotations

import http.client
import ssl
import sys
from contextlib import closing
from fnmatch import fnmatchcase
from functools import lru_cache
from time import perf_counter
from urllib.parse import urlsplit

_HOST = "api.openai.com"
_TIMEOUT = 5


@lru_cache(maxsize=1)
def _tls_context() -> ssl.SSLContext:
    # Load Windows trust anchors once, on the worker, not on every timer tick.
    return ssl.create_default_context()


def _proxy_address(server: str, bypass: str) -> tuple[str, int] | None:
    # Match host exceptions without resolving the API host outside the proxy.
    for rule in bypass.lower().split(";"):
        rule = rule.strip()
        if rule and (fnmatchcase(_HOST, rule) or fnmatchcase(_HOST + ":443", rule)):
            return None
    address = server.strip().rstrip(";")
    if "=" in address:
        routes = {}
        for item in address.split(";"):
            scheme, target = item.split("=", 1)
            routes[scheme.strip().lower()] = target.strip()
        if "https" not in routes:
            if not routes.keys() <= {"http", "ftp"}:
                raise ValueError("Unsupported proxy")
            return None  # A proxy for HTTP only does not cover HTTPS.
        address = routes["https"]
    parts = urlsplit(address if "://" in address else "http://" + address)
    if (parts.scheme != "http" or not parts.hostname or parts.username is not None
            or parts.port == 0 or parts.path not in ("", "/") or parts.query or parts.fragment):
        raise ValueError("Expected an HTTP CONNECT proxy without credentials")
    return parts.hostname, parts.port or 80


def _system_proxy() -> tuple[str, int] | None:
    """Read the current Windows user's manual HTTPS proxy, never shell overrides."""
    if sys.platform != "win32":
        raise OSError("Windows proxy settings unavailable")
    import winreg

    key = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as settings:
        def read(name):
            try:
                return winreg.QueryValueEx(settings, name)[0]
            except FileNotFoundError:
                return None

        # A PAC script can mandate a proxy. Never silently try a direct route.
        if read("AutoConfigURL"):
            raise ValueError("Automatic proxy scripts are unsupported")
        if not read("ProxyEnable"):
            return None
        return _proxy_address(str(read("ProxyServer") or ""), str(read("ProxyOverride") or ""))


def measure_latency() -> int | None:
    """Milliseconds from HEAD send to response headers, after CONNECT and TLS.

    This measures an HTTP round trip, not model generation time. Every probe
    uses a fresh connection. No cookies, API keys, redirects or direct retries.
    """
    try:
        proxy = _system_proxy()
        host, port = proxy or (_HOST, 443)
        connection = http.client.HTTPSConnection(
            host, port, timeout=_TIMEOUT, context=_tls_context()
        )
        with closing(connection) as conn:
            if proxy:
                conn.set_tunnel(_HOST, 443)
            conn.connect()
            start = perf_counter()
            conn.request("HEAD", "/v1/models", headers={"Accept": "application/json", "Connection": "close"})
            with conn.getresponse() as response:
                elapsed = perf_counter() - start
                # A missing API key or unsupported method still proves reachability.
                if response.status not in (401, 404, 405) and not 200 <= response.status < 300:
                    return None
                if response.getheader("Proxy-Authenticate") or response.headers.get_content_type() == "text/html":
                    return None
                if elapsed <= _TIMEOUT:
                    return max(1, round(elapsed * 1000))
    except (http.client.HTTPException, OSError, ValueError, OverflowError):
        return None
    return None
