from __future__ import annotations

import json
import os
import random
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from http.client import HTTPException, HTTPResponse
from typing import Any, Dict, Iterator, List, Mapping, Optional, Union

from ._errors import KhumlyError, error_from_response, status_for_code
from ._sse import SSEMessage, iter_sse
from ._types import (
    Approval,
    Content,
    DownloadedFile,
    Event,
    EventPage,
    FilePage,
    Me,
    MessageResult,
    Model,
    QueuedMessage,
    RunResult,
    Schedule,
    Session,
    SessionPage,
    StoredEvent,
    StreamEvent,
    Upload,
    WorkspaceFile,
    stream_event,
)
from ._version import __version__

DEFAULT_BASE_URL = "https://agent.khumly.com/v1"
_DEFAULT_WAIT = 120
_MAX_UPLOAD = 20 * 1024 * 1024
_IDEMPOTENT = {"GET", "HEAD", "PUT", "DELETE", "OPTIONS"}
_KEY_ID = re.compile(r"^(khk_[a-z2-7]{12}_)")
_MIME = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
    "heic": "image/heic",
    "pdf": "application/pdf",
    "txt": "text/plain",
    "md": "text/markdown",
    "csv": "text/csv",
    "json": "application/json",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "zip": "application/zip",
}


def _seg(value: str) -> str:
    if not isinstance(value, str) or not value:
        raise KhumlyError(0, "bad_request", "an id is required")
    return urllib.parse.quote(value, safe="")


def _unwrap(r: Any, key: str) -> Any:
    return r[key] if isinstance(r, dict) and key in r else r


class _Transport:
    def __init__(self, api_key: str, base_url: str, timeout: float, max_retries: int, retry_base_delay: float, max_retry_delay: float, headers: Mapping[str, str]) -> None:
        self.__api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.retry_base_delay = retry_base_delay
        self.max_retry_delay = max_retry_delay
        self.headers = dict(headers)
        self._opener = urllib.request.build_opener()

    @property
    def key_hint(self) -> str:
        m = _KEY_ID.match(self.__api_key)
        return f"{m.group(1)}…" if m else "khk_…"

    def url(self, path: str, query: Optional[Mapping[str, Any]] = None) -> str:
        u = self.base_url + (path if path.startswith("/") else "/" + path)
        if query:
            q = {k: (str(v).lower() if isinstance(v, bool) else str(v)) for k, v in query.items() if v is not None and v != ""}
            if q:
                u += "?" + urllib.parse.urlencode(q)
        return u

    def _backoff(self, attempt: int) -> float:
        base = self.retry_base_delay * (2**attempt)
        return min(self.max_retry_delay, base / 2 + random.random() * base / 2)

    def open(
        self,
        method: str,
        path: str,
        *,
        query: Optional[Mapping[str, Any]] = None,
        json_body: Any = None,
        data: Optional[bytes] = None,
        content_type: Optional[str] = None,
        accept: str = "application/json",
        headers: Optional[Mapping[str, str]] = None,
        timeout: Optional[float] = None,
        retry: bool = True,
    ) -> HTTPResponse:
        """A successful response, still open. Raises KhumlyError for any failure (after retries)."""
        url = self.url(path, query)
        h = {"accept": accept, "user-agent": f"khumly-python/{__version__}", "x-khumly-sdk": f"python/{__version__}"}
        h.update(self.headers)
        if headers:
            h.update(headers)
        body: Optional[bytes] = None
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            h["content-type"] = "application/json"
        elif data is not None:
            body = data
            h["content-type"] = content_type or "application/octet-stream"
        h["authorization"] = f"Bearer {self.__api_key}"
        t = self.timeout if timeout is None else timeout
        attempt = 0
        while True:
            req = urllib.request.Request(url, data=body, method=method, headers=h)
            try:
                return self._opener.open(req, timeout=t)
            except urllib.error.HTTPError as e:
                try:
                    raw = e.read()
                except Exception:  # noqa: BLE001 - a broken error body still makes an error
                    raw = b""
                err = error_from_response(e.code, str(e.reason or ""), _lower(e.headers), raw)
                e.close()
                if e.code in (429, 503) and retry and attempt < self.max_retries:
                    wait = err.retry_after if err.retry_after is not None else self._backoff(attempt)
                    if wait <= self.max_retry_delay:
                        time.sleep(wait)
                        attempt += 1
                        continue
                raise err from None
            except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, HTTPException, OSError) as e:
                err = _transport_error(e)
                if err.code == "network_error" and retry and method in _IDEMPOTENT and attempt < self.max_retries:
                    time.sleep(self._backoff(attempt))
                    attempt += 1
                    continue
                raise err from None

    def json(self, method: str, path: str, **kw: Any) -> Any:
        resp = self.open(method, path, **kw)
        try:
            raw = resp.read()
        except (socket.timeout, TimeoutError, OSError, HTTPException) as e:
            raise _transport_error(e) from None
        finally:
            resp.close()
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError:
            raise KhumlyError(resp.status, "bad_response", "the API did not answer JSON") from None


def _lower(headers: Any) -> Dict[str, str]:
    try:
        return {k.lower(): v for k, v in headers.items()}
    except Exception:  # noqa: BLE001
        return {}


def _transport_error(e: BaseException) -> KhumlyError:
    reason = getattr(e, "reason", None)
    if isinstance(e, socket.timeout) or isinstance(reason, socket.timeout) or isinstance(e, TimeoutError):
        return KhumlyError(0, "request_timeout", "the request took too long")
    return KhumlyError(0, "network_error", f"could not reach the Khumly API: {reason or e}")


def _lines(resp: HTTPResponse) -> Iterator[bytes]:
    while True:
        line = resp.readline()
        if not line:
            return
        yield line


class EventStream:
    """An iterator of stream events. Use it in a ``for`` loop; ``close()`` (or ``with``) ends it early."""

    def __init__(self, gen: Iterator[StreamEvent]) -> None:
        self._gen = gen

    def __iter__(self) -> "EventStream":
        return self

    def __next__(self) -> StreamEvent:
        return next(self._gen)

    def close(self) -> None:
        close = getattr(self._gen, "close", None)
        if close:
            close()

    def __enter__(self) -> "EventStream":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def _parse(msg: SSEMessage) -> Optional[StreamEvent]:
    if msg.event == "error":
        try:
            d = json.loads(msg.data)
        except ValueError:
            d = {}
        d = d if isinstance(d, dict) else {}
        code = d.get("code") if isinstance(d.get("code"), str) else "stream_error"
        raise KhumlyError(
            status_for_code(code),
            code,
            d.get("message") if isinstance(d.get("message"), str) else "the stream ended with an error",
            message_id=d.get("message_id") if isinstance(d.get("message_id"), str) else None,
            session_id=d.get("session_id") if isinstance(d.get("session_id"), str) else None,
            body=d,
        )
    try:
        d = json.loads(msg.data)
    except ValueError:
        return None
    return stream_event(msg.event, d) if isinstance(d, dict) else None


def _events(resp: HTTPResponse) -> Iterator[StreamEvent]:
    """Events of one open SSE response; a dead or cut connection raises ``stream_interrupted``."""
    try:
        for msg in iter_sse(_lines(resp)):
            ev = _parse(msg)
            if ev is not None:
                yield ev
    except KhumlyError:
        raise
    except (socket.timeout, TimeoutError) as e:
        raise KhumlyError(0, "stream_interrupted", f"no data for too long ({e})") from None
    except (OSError, HTTPException, ValueError) as e:
        raise KhumlyError(0, "stream_interrupted", f"the stream broke: {e}") from None
    finally:
        resp.close()


class Sessions:
    def __init__(self, t: _Transport) -> None:
        self._t = t

    def list(self, cursor: Optional[str] = None, limit: Optional[int] = None) -> SessionPage:
        r = self._t.json("GET", "/sessions", query={"cursor": cursor, "limit": limit}) or {}
        return SessionPage([Session.from_dict(s) for s in r.get("sessions") or []], r.get("next"))

    def create(self, model: Optional[str] = None, title: Optional[str] = None) -> Session:
        body = {k: v for k, v in {"model": model, "title": title}.items() if v}
        return Session.from_dict(_unwrap(self._t.json("POST", "/sessions", json_body=body), "session"))

    def get(self, session_id: str) -> Session:
        return Session.from_dict(_unwrap(self._t.json("GET", f"/sessions/{_seg(session_id)}"), "session"))

    def update(self, session_id: str, title: Optional[str] = None, archived: Optional[bool] = None) -> Session:
        body: Dict[str, Any] = {}
        if title is not None:
            body["title"] = title
        if archived is not None:
            body["archived"] = archived
        return Session.from_dict(_unwrap(self._t.json("PATCH", f"/sessions/{_seg(session_id)}", json_body=body), "session"))

    def delete(self, session_id: str) -> None:
        self._t.json("DELETE", f"/sessions/{_seg(session_id)}")

    def events(self, session_id: str, after: Optional[int] = None, limit: Optional[int] = None) -> EventPage:
        r = self._t.json("GET", f"/sessions/{_seg(session_id)}/events", query={"after": after, "limit": limit}) or {}
        return EventPage([Event.from_dict(e) for e in r.get("events") or []], int(r.get("revision") or 0))

    def send(self, session_id: str, content: Content, model: Optional[str] = None, wait: Union[bool, int, float, None] = None) -> Union[QueuedMessage, MessageResult]:
        """Queue a message (returns at once), or with ``wait`` (True = 120 s, or seconds up to 600) get the answer."""
        body: Dict[str, Any] = {"content": content}
        if model:
            body["model"] = model
        path = f"/sessions/{_seg(session_id)}/messages"
        if not wait:
            r = self._t.json("POST", path, json_body=body) or {}
            return QueuedMessage(str(r.get("message_id") or ""), "queued")
        body["wait"] = wait
        seconds = _DEFAULT_WAIT if wait is True else float(wait)
        r = self._t.json("POST", path, json_body=body, timeout=max(self._t.timeout, seconds + 30)) or {}
        return MessageResult(
            message_id=str(r.get("message_id") or ""),
            session_id=str(r.get("session_id") or session_id),
            state="failed" if r.get("state") == "failed" else "done",
            output_text=r.get("output_text") if isinstance(r.get("output_text"), str) else "",
            error=r.get("error") or None,
            events=[Event.from_dict(e) for e in r.get("events") or []],
        )

    def send_stream(self, session_id: str, content: Content, model: Optional[str] = None, idle_timeout: float = 60.0) -> EventStream:
        """Send a message and stream this turn; the iteration ends after the ``done`` event."""
        body: Dict[str, Any] = {"content": content, "stream": True}
        if model:
            body["model"] = model
        resp = self._t.open("POST", f"/sessions/{_seg(session_id)}/messages", json_body=body, accept="text/event-stream", timeout=max(idle_timeout, self._t.timeout))

        def gen() -> Iterator[StreamEvent]:
            message_id: Optional[str] = None
            inner = _events(resp)
            try:
                for ev in inner:
                    if ev.type == "message" and message_id is None:
                        message_id = ev.data.get("message_id")
                    yield ev
                    if ev.type == "done":
                        return
            except KhumlyError as e:
                if e.code != "stream_interrupted":
                    raise
            finally:
                inner.close()
            raise KhumlyError(
                0,
                "stream_interrupted",
                "the stream ended before the answer" + (f" (message {message_id} keeps running: follow it with sessions.stream)" if message_id else ""),
                message_id=message_id,
                session_id=session_id,
            )

        return EventStream(gen())

    def stream(self, session_id: str, after: Optional[int] = None, reconnect: bool = True, idle_timeout: float = 60.0) -> EventStream:
        """Everything that happens in a session, live, until you stop (break, ``close()``).

        Reconnects by itself from the last ``seq`` seen (the server ends streams after 30 minutes).
        """
        path = f"/sessions/{_seg(session_id)}/stream"

        def gen() -> Iterator[StreamEvent]:
            last = after
            failures = 0
            while True:
                opened = time.monotonic()
                inner: Optional[Iterator[StreamEvent]] = None
                try:
                    resp = self._t.open("GET", path, query={"after": last}, accept="text/event-stream", timeout=idle_timeout)
                    inner = _events(resp)
                    for ev in inner:
                        if isinstance(ev, StoredEvent):
                            if last is not None and ev.seq <= last:
                                continue
                            last = ev.seq
                        failures = 0
                        yield ev
                except KhumlyError as e:
                    transient = e.code in ("stream_interrupted", "network_error", "request_timeout") or e.status in (429, 503)
                    if not reconnect or not transient:
                        raise
                finally:
                    if inner is not None:
                        inner.close()  # type: ignore[attr-defined]
                if not reconnect:
                    return
                if time.monotonic() - opened > 60:
                    failures = 0
                failures += 1
                if failures > 6:
                    raise KhumlyError(0, "stream_interrupted", "the stream kept dropping", session_id=session_id)
                time.sleep(min(10.0, 0.25 * (2 ** (failures - 1))))

        return EventStream(gen())

    def stop(self, session_id: str) -> bool:
        r = self._t.json("POST", f"/sessions/{_seg(session_id)}/stop", json_body={}) or {}
        return bool(r.get("stopped"))


class Approvals:
    def __init__(self, t: _Transport) -> None:
        self._t = t

    def list(self) -> List[Approval]:
        r = _unwrap(self._t.json("GET", "/approvals"), "approvals") or []
        return [Approval.from_dict(a) for a in r if isinstance(a, dict)]

    def answer(self, approval_id: str, decision: str, answer: Any = None) -> None:
        """``decision``: "allowed-once", "rejected" or "cancelled"; ``answer`` for a question."""
        body: Dict[str, Any] = {"decision": decision}
        if answer is not None:
            body["answer"] = answer
        self._t.json("POST", f"/approvals/{_seg(approval_id)}", json_body=body)


def _filename(disposition: Optional[str], fallback: str) -> str:
    if disposition:
        m = re.search(r"filename\*\s*=\s*(?:UTF-8|utf-8)?''([^;]+)", disposition)
        if m:
            return urllib.parse.unquote(m.group(1).strip())
        m = re.search(r'filename\s*=\s*"?([^";]+)"?', disposition)
        if m:
            return m.group(1).strip()
    return fallback.rsplit("/", 1)[-1] or "file"


class Files:
    def __init__(self, t: _Transport) -> None:
        self._t = t

    def upload(self, data: Union[bytes, bytearray, memoryview, str, "os.PathLike[str]", Any], mime: Optional[str] = None, filename: Optional[str] = None) -> Upload:
        """Upload bytes, a file path or a binary file object (at most 20 MB)."""
        if isinstance(data, (str, os.PathLike)) and not isinstance(data, (bytes, bytearray)):
            path = os.fspath(data)
            filename = filename or os.path.basename(path)
            with open(path, "rb") as f:
                payload = f.read(_MAX_UPLOAD + 1)
        elif isinstance(data, (bytes, bytearray, memoryview)):
            payload = bytes(data)
        elif hasattr(data, "read"):
            payload = data.read(_MAX_UPLOAD + 1)
            filename = filename or os.path.basename(getattr(data, "name", "") or "") or None
        else:
            raise KhumlyError(0, "bad_request", "upload takes bytes, a path or a binary file object")
        if not payload:
            raise KhumlyError(0, "bad_request", "the file is empty")
        if len(payload) > _MAX_UPLOAD:
            raise KhumlyError(0, "too_large", "a file can be at most 20 MB")
        ext = filename.rsplit(".", 1)[-1].lower() if filename and "." in filename else ""
        ctype = mime or _MIME.get(ext) or "application/octet-stream"
        r = self._t.json("POST", "/uploads", data=payload, content_type=ctype, timeout=max(self._t.timeout, 300)) or {}
        return Upload(str(r.get("r2_key") or ""), str(r.get("mime") or ctype), int(r.get("size") or len(payload)))

    def list(self, limit: Optional[int] = None, after: Optional[str] = None) -> FilePage:
        r = self._t.json("GET", "/files", query={"limit": limit, "after": after}) or {}
        files = [WorkspaceFile(str(f.get("path") or ""), int(f.get("size") or 0), int(f.get("mtime") or 0), bool(f.get("dir"))) for f in r.get("files") or [] if isinstance(f, dict)]
        return FilePage(files, r.get("next"))

    def download(self, path: str) -> DownloadedFile:
        """A workspace file (``path`` as ``list()`` gives it, for example ``workspace/report.xlsx``)."""
        resp = self._t.open("GET", "/files/download", query={"path": path}, accept="*/*", timeout=max(self._t.timeout, 300))
        try:
            content = resp.read()
            headers = _lower(resp.headers)
        except (socket.timeout, TimeoutError, OSError, HTTPException) as e:
            raise _transport_error(e) from None
        finally:
            resp.close()
        return DownloadedFile(_filename(headers.get("content-disposition"), path), headers.get("content-type", "application/octet-stream"), content)


class Schedules:
    def __init__(self, t: _Transport) -> None:
        self._t = t

    def list(self) -> List[Schedule]:
        r = _unwrap(self._t.json("GET", "/schedules"), "schedules") or []
        return [Schedule.from_dict(s) for s in r if isinstance(s, dict)]

    def create(self, **fields: Any) -> Schedule:
        """``name``, ``prompt``, ``kind`` ("once" | "daily" | "weekly"), ``at`` (ms) or ``time`` ("HH:MM"), ``days``, ``tz``, ``target``, ``model``."""
        return Schedule.from_dict(_unwrap(self._t.json("POST", "/schedules", json_body=fields), "schedule"))

    def update(self, schedule_id: str, **fields: Any) -> Schedule:
        return Schedule.from_dict(_unwrap(self._t.json("PATCH", f"/schedules/{_seg(schedule_id)}", json_body=fields), "schedule"))

    def delete(self, schedule_id: str) -> None:
        self._t.json("DELETE", f"/schedules/{_seg(schedule_id)}")

    def run(self, schedule_id: str) -> Dict[str, Any]:
        """Run now. Returns ``{"session_id", "message_id", ...}``; 409 ``conflict`` while another turn runs."""
        return self._t.json("POST", f"/schedules/{_seg(schedule_id)}/run", json_body={}) or {}


class ChatCompletionStream:
    """OpenAI-style chunks (dicts). ``session_id`` is known before the first chunk."""

    def __init__(self, resp: HTTPResponse) -> None:
        self._resp = resp
        self.session_id: Optional[str] = _lower(resp.headers).get("x-khumly-session")
        self._gen = self._chunks()

    def _chunks(self) -> Iterator[Dict[str, Any]]:
        try:
            for msg in iter_sse(_lines(self._resp)):
                data = msg.data.strip()
                if data == "[DONE]":
                    return
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                if isinstance(chunk, dict) and isinstance(chunk.get("error"), dict):
                    e = chunk["error"]
                    code = e.get("code") if isinstance(e.get("code"), str) else "stream_error"
                    raise KhumlyError(status_for_code(code), code, str(e.get("message") or "the stream ended with an error"), body=chunk)
                if isinstance(chunk, dict):
                    yield chunk
        except (socket.timeout, TimeoutError) as e:
            raise KhumlyError(0, "stream_interrupted", f"no data for too long ({e})") from None
        except (OSError, HTTPException) as e:
            raise KhumlyError(0, "stream_interrupted", f"the stream broke: {e}") from None
        finally:
            self._resp.close()

    def __iter__(self) -> "ChatCompletionStream":
        return self

    def __next__(self) -> Dict[str, Any]:
        return next(self._gen)

    def close(self) -> None:
        self._gen.close()

    def __enter__(self) -> "ChatCompletionStream":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


class Completions:
    def __init__(self, t: _Transport) -> None:
        self._t = t

    def create(self, *, model: str = "khumly-agent", messages: List[Dict[str, Any]], stream: bool = False, session_id: Optional[str] = None, timeout: float = 660.0, **extra: Any) -> Any:
        """OpenAI's chat.completions.create on your agent. Returns the completion dict, or a ``ChatCompletionStream``."""
        body: Dict[str, Any] = {"model": model, "messages": messages, **extra}
        headers = {"x-khumly-session": session_id} if session_id else None
        if stream:
            body["stream"] = True
            resp = self._t.open("POST", "/chat/completions", json_body=body, accept="text/event-stream", headers=headers, timeout=max(self._t.timeout, timeout))
            return ChatCompletionStream(resp)
        return self._t.json("POST", "/chat/completions", json_body=body, headers=headers, timeout=max(self._t.timeout, timeout))


class _Chat:
    def __init__(self, t: _Transport) -> None:
        self.completions = Completions(t)


class Khumly:
    """The Khumly Agent API client.

    >>> client = Khumly()                      # reads KHUMLY_API_KEY
    >>> print(client.run("สรุปยอดขายวันนี้").output_text)
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        *,
        timeout: float = 60.0,
        max_retries: int = 3,
        retry_base_delay: float = 0.5,
        max_retry_delay: float = 60.0,
        headers: Optional[Mapping[str, str]] = None,
    ) -> None:
        key = (api_key if api_key is not None else os.environ.get("KHUMLY_API_KEY", "")).strip()
        if not key:
            raise KhumlyError(0, "unauthorized", 'no API key: pass api_key= or set KHUMLY_API_KEY (make one at my.khumly.com → "API และ SDK")')
        if any(c.isspace() for c in key):
            raise KhumlyError(0, "unauthorized", "the API key contains spaces or line breaks")
        url = base_url or os.environ.get("KHUMLY_BASE_URL") or DEFAULT_BASE_URL
        self._t = _Transport(key, url, timeout, max_retries, retry_base_delay, max_retry_delay, headers or {})
        self.sessions = Sessions(self._t)
        self.approvals = Approvals(self._t)
        self.files = Files(self._t)
        self.schedules = Schedules(self._t)
        self.chat = _Chat(self._t)

    @property
    def base_url(self) -> str:
        return self._t.base_url

    @property
    def key_hint(self) -> str:
        """``khk_<id>_…``: which key this client uses, safe to log."""
        return self._t.key_hint

    def __repr__(self) -> str:
        return f"Khumly(base_url={self.base_url!r}, key={self.key_hint!r})"

    def run(self, input: Content, session_id: Optional[str] = None, model: Optional[str] = None, title: Optional[str] = None, timeout: Optional[float] = None) -> RunResult:
        """One call, one answer: makes a session (unless ``session_id``), sends ``input`` and waits for the answer."""
        body: Dict[str, Any] = {"input": input}
        if session_id:
            body["session_id"] = session_id
        if model:
            body["model"] = model
        if title:
            body["title"] = title
        if timeout is not None:
            body["timeout"] = timeout
        wait = _DEFAULT_WAIT if timeout is None else timeout
        r = self._t.json("POST", "/run", json_body=body, timeout=max(self._t.timeout, wait + 30)) or {}
        return RunResult(
            session_id=str(r.get("session_id") or session_id or ""),
            message_id=str(r.get("message_id") or ""),
            state="failed" if r.get("state") == "failed" else "done",
            output_text=r.get("output_text") if isinstance(r.get("output_text"), str) else "",
            error=r.get("error") or None,
        )

    def me(self) -> Me:
        return Me.from_dict(self._t.json("GET", "/me") or {})

    def models(self) -> List[Model]:
        r = _unwrap(self._t.json("GET", "/models"), "data") or []
        return [Model.from_dict(m) for m in r if isinstance(m, dict)]

