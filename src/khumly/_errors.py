from __future__ import annotations

import email.utils
import json
import time
from typing import Any, Dict, Mapping, Optional

_STATUS_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    409: "conflict",
    429: "rate_limited",
    503: "agent_unavailable",
    504: "timeout",
}
_CODE_STATUS = {code: status for status, code in _STATUS_CODES.items()}


class KhumlyError(Exception):
    """Every failure the SDK reports.

    ``status`` is the HTTP status, or 0 for client-side failures (``network_error``, ``request_timeout``,
    ``stream_interrupted``). ``code`` is the API's ``error.code``. ``retry_after`` is in seconds. For a ``timeout``
    (504) ``message_id`` is the message that keeps running. For a ``forbidden`` (403) from a tool, ``required_scope`` is
    the scope the key lacks (for example ``books:write``).
    """

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        *,
        retry_after: Optional[float] = None,
        message_id: Optional[str] = None,
        session_id: Optional[str] = None,
        request_id: Optional[str] = None,
        required_scope: Optional[str] = None,
        body: Any = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after
        self.message_id = message_id
        self.session_id = session_id
        self.request_id = request_id
        self.required_scope = required_scope
        self.body = body

    def __str__(self) -> str:
        return f"{self.code} ({self.status}): {self.message}" if self.status else f"{self.code}: {self.message}"

    def __repr__(self) -> str:
        return f"KhumlyError(status={self.status!r}, code={self.code!r}, message={self.message!r})"


def code_for_status(status: int) -> str:
    return _STATUS_CODES.get(status) or ("server_error" if status >= 500 else "http_error")


def status_for_code(code: str) -> int:
    return _CODE_STATUS.get(code, 0)


def parse_retry_after(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    v = value.strip()
    try:
        return float(v)
    except ValueError:
        pass
    try:
        at = email.utils.parsedate_to_datetime(v)
    except (TypeError, ValueError, IndexError):
        return None
    if at is None:
        return None
    return max(0.0, at.timestamp() - time.time())


def error_from_response(status: int, reason: str, headers: Mapping[str, str], raw: bytes) -> KhumlyError:
    text = raw.decode("utf-8", "replace") if raw else ""
    body: Any = None
    if text:
        try:
            body = json.loads(text)
        except ValueError:
            body = None
    e: Dict[str, Any] = body.get("error") if isinstance(body, dict) and isinstance(body.get("error"), dict) else {}
    code = e.get("code") if isinstance(e.get("code"), str) and e.get("code") else code_for_status(status)
    if isinstance(e.get("message"), str) and e.get("message"):
        message = e["message"]
    elif text and body is None:
        message = text[:300]
    else:
        message = reason or f"HTTP {status}"
    return KhumlyError(
        status,
        code,
        message,
        retry_after=parse_retry_after(headers.get("retry-after")),
        message_id=e.get("message_id") if isinstance(e.get("message_id"), str) else None,
        session_id=e.get("session_id") if isinstance(e.get("session_id"), str) else None,
        request_id=headers.get("x-request-id") or headers.get("cf-ray"),
        required_scope=e.get("required_scope") if isinstance(e.get("required_scope"), str) else None,
        body=body,
    )
