"""Small HTTP client for public MOEX ISS pages.

No credentials. Retries are bounded. TLS is verified first; after a certificate
error the same request is retried once without verification. That fallback
exists for networks that intercept TLS.
"""

from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.request

USER_AGENT = "moex-bond-offer-agents/1.0 (public ISS reader)"
DEFAULT_TIMEOUT = 20.0
_prefer_insecure = False


class FetchError(RuntimeError):
    def __init__(self, url: str, message: str) -> None:
        super().__init__(message)
        self.url = url
        self.message = message


def _is_ssl_error(exc: BaseException) -> bool:
    blob = f"{type(exc).__name__}: {exc}".lower()
    return "certificate" in blob or "ssl" in blob or "tls" in blob


def get_bytes(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    attempts: int = 3,
    data: bytes | None = None,
    content_type: str | None = None,
) -> bytes:
    global _prefer_insecure
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json,text/html;q=0.9,*/*;q=0.8"}
    if content_type:
        headers["Content-Type"] = content_type
    last_error: Exception | None = None
    insecure = _prefer_insecure
    for attempt in range(1, attempts + 1):
        try:
            request = urllib.request.Request(url, data=data, headers=headers)
            context = ssl._create_unverified_context() if insecure else ssl.create_default_context()
            with urllib.request.urlopen(request, timeout=timeout, context=context) as response:
                if insecure:
                    _prefer_insecure = True
                return response.read()
        except Exception as exc:  # noqa: BLE001 — network boundary
            last_error = exc
            if _is_ssl_error(exc) and not insecure:
                insecure = True
                _prefer_insecure = True
                continue
            if attempt == attempts or not isinstance(exc, (urllib.error.URLError, TimeoutError)):
                break
            time.sleep(min(2.0, 0.4 * attempt))
    raise FetchError(url, f"SOURCE_NOT_AVAILABLE: {last_error}")


def get_json(url: str, *, timeout: float = DEFAULT_TIMEOUT, pause_s: float = 0.0) -> dict:
    if pause_s:
        time.sleep(pause_s)
    raw = get_bytes(url, timeout=timeout)
    text = raw.decode("utf-8-sig", errors="replace").lstrip()
    if text.startswith("<"):
        raise FetchError(url, "SOURCE_NOT_AVAILABLE: HTML instead of JSON")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise FetchError(url, f"SOURCE_NOT_AVAILABLE: invalid JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise FetchError(url, "SOURCE_NOT_AVAILABLE: JSON root is not an object")
    return data
