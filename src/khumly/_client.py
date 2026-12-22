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
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Union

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
    MyPlugins,
    PluginSearchResult,
    QueuedMessage,
    RunResult,
    Schedule,
    Session,
    SessionPage,
    StoredEvent,
    StreamEvent,
    Tool,
    ToolCallResult,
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


class Flows:
    """Flows: no-code automations like n8n. Runs and flows are plain dicts (see the API reference)."""

    def __init__(self, t: _Transport) -> None:
        self._t = t

    def list(self) -> List[Dict[str, Any]]:
        return _unwrap(self._t.json("GET", "/flows"), "flows") or []

    def get(self, flow_id: str) -> Dict[str, Any]:
        """``{"flow", "doc", "webhooks", ...}``."""
        return self._t.json("GET", f"/flows/{_seg(flow_id)}") or {}

    def create(self, flow: Dict[str, Any]) -> Dict[str, Any]:
        return self._t.json("POST", "/flows", json_body={"flow": flow}) or {}

    def save(self, flow_id: str, flow: Dict[str, Any], version: Optional[int] = None) -> Dict[str, Any]:
        """Save a new version; pass the ``version`` you edited (a newer one answers 409 ``conflict``)."""
        body: Dict[str, Any] = {"flow": flow}
        if version is not None:
            body["version"] = version
        return self._t.json("PUT", f"/flows/{_seg(flow_id)}", json_body=body) or {}

    def set_enabled(self, flow_id: str, enabled: bool) -> Dict[str, Any]:
        return self._t.json("PATCH", f"/flows/{_seg(flow_id)}", json_body={"enabled": enabled}) or {}

    def delete(self, flow_id: str) -> None:
        self._t.json("DELETE", f"/flows/{_seg(flow_id)}")

    def run(self, flow_id: str, data: Any = None, *, trigger: Optional[str] = None, vars: Optional[Dict[str, Any]] = None, wait: Optional[int] = None) -> Dict[str, Any]:
        """Start a run (the flow must be on). With ``wait`` (≤ 25 s) it answers once done or after that long."""
        body: Dict[str, Any] = {"data": {} if data is None else data}
        if trigger:
            body["trigger"] = trigger
        if vars:
            body["vars"] = vars
        if wait is not None:
            body["wait"] = wait
        return _unwrap(self._t.json("POST", f"/flows/{_seg(flow_id)}/run", json_body=body), "run") or {}

    def runs(self, flow: Optional[str] = None, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        return _unwrap(self._t.json("GET", "/flows/runs", query={"flow": flow, "limit": limit}), "runs") or []

    def get_run(self, run_id: str) -> Dict[str, Any]:
        """``{"run", "steps", "outputs"}``."""
        return self._t.json("GET", f"/flows/runs/{_seg(run_id)}") or {}

    def stop_run(self, run_id: str) -> Dict[str, Any]:
        return _unwrap(self._t.json("POST", f"/flows/runs/{_seg(run_id)}/stop", json_body={}), "run") or {}

    def run_step(self, node: Dict[str, Any], input: Any = None, *, steps: Optional[Dict[str, Any]] = None, wait: Optional[int] = None) -> Dict[str, Any]:
        """One Khumly step on its own (``node = {"type", "params"}``): ``{"run", "output"}`` or ``{"run", "poll"}``."""
        body: Dict[str, Any] = {"node": node, "input": {} if input is None else input}
        if steps:
            body["steps"] = steps
        if wait is not None:
            body["wait"] = wait
        return self._t.json("POST", "/flows/steps/run", json_body=body) or {}

    def import_n8n(self, workflow: Dict[str, Any], *, save: bool = False, name: Optional[str] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"workflow": workflow, "save": save}
        if name:
            body["name"] = name
        return self._t.json("POST", "/flows/import/n8n", json_body=body) or {}

    def export_n8n(self, flow_id: str) -> Dict[str, Any]:
        return self._t.json("GET", f"/flows/{_seg(flow_id)}/export/n8n") or {}


class Tools:
    """The assistant's own tools for this key, by group (flows, books, series, audio, games, plugins).

    A group shows once Khumly opens it, it is on for the account and the key has one of its scopes
    (``<group>:read`` / ``<group>:write``).
    """

    def __init__(self, t: _Transport) -> None:
        self._t = t

    def list(self) -> List[Tool]:
        """The tools this key may call (empty until a group is open for it)."""
        r = _unwrap(self._t.json("GET", "/tools"), "data") or []
        return [Tool.from_dict(x) for x in r if isinstance(x, dict)]

    def get(self, name: str) -> Tool:
        """One tool: its ``input_schema``, group, scope and credits. 404 ``not_found`` when the key has no such tool."""
        return Tool.from_dict(self._t.json("GET", f"/tools/{_seg(name)}") or {})

    def call(self, name: str, arguments: Optional[Dict[str, Any]] = None, *, timeout: Optional[float] = None) -> ToolCallResult[Any]:
        """Call a tool as the key's owner, with the same checks and credits as in the app.

        A tool's own refusal is an answer (``is_error`` True, ``result`` its message), not a raise; a missing write
        scope raises ``forbidden`` (403) with ``required_scope``.
        """
        r = self._t.json("POST", f"/tools/{_seg(name)}/call", json_body={"arguments": {} if arguments is None else arguments}, timeout=timeout)
        return ToolCallResult.from_dict(r)


class Plugins:
    """The plugin library (the ``plugins`` tool group, scope ``plugins:read``)."""

    def __init__(self, t: _Transport) -> None:
        self._t = t

    def search(self, q: str, *, limit: Optional[int] = None, free: bool = False, from_: Union[str, Sequence[str], None] = None, mode: Optional[str] = None) -> ToolCallResult[PluginSearchResult]:
        """Search Khumly's own tools, the marketplace and the open plugin library (``plugins_search``).

        ``from_``: ``"khumly"``, ``"market"``, ``"world"`` or a list of them (default all three); ``free``: free and
        included ones only; ``mode``: ``"words"`` (default) or ``"meaning"``. ``result`` is a ``PluginSearchResult``.
        """
        q = q.strip() if isinstance(q, str) else ""
        if not q:
            raise KhumlyError(0, "bad_request", "q is needed: what the task needs, in any language")
        places = None if from_ is None else (from_ if isinstance(from_, str) else ",".join(from_))
        r = self._t.json("GET", "/plugins/search", query={"q": q, "limit": limit, "free": "true" if free else None, "from": places, "mode": mode})
        return ToolCallResult.from_dict(r, PluginSearchResult.from_dict)

    def mine(self) -> ToolCallResult[MyPlugins]:
        """The assistant's own plugins and skills (``plugins_mine``). ``result`` is a ``MyPlugins``."""
        return ToolCallResult.from_dict(self._t.json("GET", "/plugins/mine"), MyPlugins.from_dict)


def _given(fields: Mapping[str, Any]) -> Dict[str, Any]:
    """The fields that were given (``None`` left out)."""
    return {k: v for k, v in fields.items() if v is not None}


def _version(v: int) -> str:
    """A version number in a path."""
    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
        raise KhumlyError(0, "bad_request", "a version is a whole number from 1")
    return str(v)


def _list_query(query: Mapping[str, Any]) -> Dict[str, Any]:
    """A query where a list becomes a comma list."""
    return {k: (",".join(str(x) for x in v) if isinstance(v, (list, tuple)) else v) for k, v in query.items()}


def _if_match(expected_version: Optional[int]) -> Optional[Dict[str, str]]:
    return {"if-match": f'"{int(expected_version)}"'} if expected_version is not None else None


class _OmniChannels:
    def __init__(self, t: _Transport) -> None:
        self._t = t

    def list(self) -> Dict[str, Any]:
        """``{"platforms", "connected"}`` (credentials masked)."""
        return self._t.json("GET", "/omnichannel/channels") or {}

    def connect(self, **fields: Any) -> Dict[str, Any]:
        """``platform``, ``credentials``, ``config``, ``connector``, ``name``, ``workspace``, ``verify``.

        Khumly Social's platforms answer a ``connect_url`` to open.
        """
        return self._t.json("POST", "/omnichannel/channels/connect", json_body=fields) or {}

    def disconnect(self, account_id: str) -> Dict[str, Any]:
        return self._t.json("DELETE", f"/omnichannel/channels/{_seg(account_id)}") or {}

    def sync_history(self, account_id: str, lookback_days: Optional[int] = None, **fields: Any) -> Dict[str, Any]:
        """Read a channel's history (connections that can), or import ``posts`` with their numbers."""
        body = _given({"lookback_days": lookback_days, **fields})
        return self._t.json("POST", f"/omnichannel/channels/{_seg(account_id)}/sync-history", json_body=body) or {}

    def templates(self) -> Dict[str, Any]:
        """Templates for custom connectors."""
        return self._t.json("GET", "/omnichannel/connectors/templates") or {}


class _OmniJobs:
    def __init__(self, t: _Transport) -> None:
        self._t = t

    def list(self, status: Optional[str] = None, limit: Optional[int] = None) -> Dict[str, Any]:
        return self._t.json("GET", "/omnichannel/jobs", query={"status": status, "limit": limit}) or {}

    def get(self, job_id: str) -> Dict[str, Any]:
        return self._t.json("GET", f"/omnichannel/jobs/{_seg(job_id)}") or {}

    def pause(self, job_id: str) -> Dict[str, Any]:
        return self._t.json("POST", f"/omnichannel/jobs/{_seg(job_id)}/pause", json_body={}) or {}

    def resume(self, job_id: str, accept_credits: Optional[float] = None) -> Dict[str, Any]:
        """``accept_credits``: the price a paid stage asked for, to go on with it."""
        return self._t.json("POST", f"/omnichannel/jobs/{_seg(job_id)}/resume", json_body=_given({"accept_credits": accept_credits})) or {}

    def rewind(self, job_id: str, to_stage: str, run: Optional[bool] = None) -> Dict[str, Any]:
        return self._t.json("POST", f"/omnichannel/jobs/{_seg(job_id)}/rewind", json_body=_given({"to_stage": to_stage, "run": run})) or {}

    def cancel(self, job_id: str) -> Dict[str, Any]:
        return self._t.json("POST", f"/omnichannel/jobs/{_seg(job_id)}/cancel", json_body={}) or {}

    def reset(self, job_id: str, scope: str = "stage") -> Dict[str, Any]:
        """``scope``: ``"stage"`` or ``"all"``."""
        return self._t.json("POST", f"/omnichannel/jobs/{_seg(job_id)}/reset", json_body={"scope": scope}) or {}


class _OmniItems:
    def __init__(self, t: _Transport) -> None:
        self._t = t

    def list(self, **query: Any) -> Dict[str, Any]:
        """``status``, ``channel``, ``campaign_id``, ``job_id``, ``workspace``, ``limit``, ``offset``."""
        return self._t.json("GET", "/omnichannel/items", query=query) or {}

    def get(self, item_id: str) -> Dict[str, Any]:
        """``{"item", "versions"}``."""
        return self._t.json("GET", f"/omnichannel/items/{_seg(item_id)}") or {}

    def create_batch(self, **fields: Any) -> Dict[str, Any]:
        """``items`` stored as given (checked for duplicates), or a brief (``channels``, ``topic``, …) the AI writes from."""
        return self._t.json("POST", "/omnichannel/items/batch", json_body=fields) or {}

    def update(self, item_id: str, version: int, **patch: Any) -> Dict[str, Any]:
        """Change part of an item; ``version`` is the one you read (a newer one answers 409)."""
        return self._t.json("PATCH", f"/omnichannel/items/{_seg(item_id)}", json_body={**patch, "version": version}) or {}

    def update_prompt(self, item_id: str, prompt_id: str, version: Optional[int] = None, **fields: Any) -> Dict[str, Any]:
        """One AI image/video prompt, by ``instruction`` or fields; the item's version is read first when not given."""
        v = version if version is not None else ((self.get(item_id).get("item") or {}).get("version"))
        return self._t.json("PATCH", f"/omnichannel/items/{_seg(item_id)}/prompts/{_seg(prompt_id)}", json_body=_given({**fields, "version": v})) or {}

    def render_media(self, item_id: str, prompt_id: Optional[str] = None) -> Dict[str, Any]:
        """Render an item's media (phase 1: 409 ``renderer_not_connected``, the prompts are kept)."""
        return self._t.json("POST", f"/omnichannel/items/{_seg(item_id)}/render-media", json_body=_given({"prompt_id": prompt_id})) or {}

    def approve(self, item_id: str, version: Optional[int] = None) -> Dict[str, Any]:
        return self._t.json("POST", f"/omnichannel/items/{_seg(item_id)}/approve", json_body=_given({"version": version})) or {}

    def publish(self, item_id: str, at: Optional[str] = None, confirm_credits: Optional[float] = None, dry_run: bool = False, version: Optional[int] = None) -> Dict[str, Any]:
        """Post an approved item now (or at ``at``). A paid channel answers ``needs_confirmation`` first: pass its credits as ``confirm_credits``."""
        body = _given({"at": at, "confirm_credits": confirm_credits, "dry_run": dry_run or None, "version": version})
        return self._t.json("POST", f"/omnichannel/items/{_seg(item_id)}/publish", json_body=body) or {}

    def schedule(self, item_id: str, at: Optional[str] = None, confirm_credits: Optional[float] = None) -> Dict[str, Any]:
        return self._t.json("POST", f"/omnichannel/items/{_seg(item_id)}/schedule", json_body=_given({"at": at, "confirm_credits": confirm_credits})) or {}

    def unschedule(self, item_id: str) -> Dict[str, Any]:
        return self._t.json("POST", f"/omnichannel/items/{_seg(item_id)}/unschedule", json_body={}) or {}

    def unpublish(self, item_id: str) -> Dict[str, Any]:
        return self._t.json("POST", f"/omnichannel/items/{_seg(item_id)}/unpublish", json_body={}) or {}

    def rollback(self, item_id: str, to_version: int, current_version: int) -> Dict[str, Any]:
        """Back to ``to_version``; ``current_version`` is the one you read."""
        return self._t.json("POST", f"/omnichannel/items/{_seg(item_id)}/rollback/{_version(to_version)}", json_body={"version": current_version}) or {}

    def delete(self, item_id: str, hard: bool = False) -> Dict[str, Any]:
        """Soft delete (restorable with ``rollback``), or ``hard``."""
        return self._t.json("DELETE", f"/omnichannel/items/{_seg(item_id)}", query={"hard": "1"} if hard else None) or {}

    def dedupe_check(self, item_id: str) -> Dict[str, Any]:
        return self._t.json("POST", f"/omnichannel/items/{_seg(item_id)}/dedupe-check", json_body={}) or {}


class _OmniAnalytics:
    def __init__(self, t: _Transport) -> None:
        self._t = t

    def sync_and_analyze(self, channels: List[str], lookback_days: int = 30, timezone: Optional[str] = None) -> Dict[str, Any]:
        """Pull each channel's history (connections that can read it), then save a report. ``reportId`` is in the answer."""
        connected = (self._t.json("GET", "/omnichannel/channels") or {}).get("connected") or []
        for c in connected:
            if isinstance(c, dict) and c.get("platform") in channels and c.get("account_id"):
                self._t.json("POST", f"/omnichannel/channels/{_seg(c['account_id'])}/sync-history", json_body={"lookback_days": lookback_days})
        body = _given({"channels": list(channels), "lookback_days": lookback_days, "timezone": timezone})
        return self._t.json("POST", "/omnichannel/analytics/insights", json_body=body) or {}

    def insights(self, **query: Any) -> Dict[str, Any]:
        """Computed now, not saved: ``channels`` (a list or a comma list), ``lookback_days``, ``timezone``, ``workspace``."""
        return self._t.json("GET", "/omnichannel/analytics/insights", query=_list_query(query)) or {}

    def save_insights(self, **fields: Any) -> Dict[str, Any]:
        """Compute and save a report: ``channels``, ``lookback_days``, ``timezone``, ``summary``, ``locale``."""
        return self._t.json("POST", "/omnichannel/analytics/insights", json_body=fields) or {}

    def winning_patterns(self) -> Dict[str, Any]:
        return self._t.json("GET", "/omnichannel/analytics/winning-patterns") or {}

    def report(self, report_id: str) -> Dict[str, Any]:
        return self._t.json("GET", f"/omnichannel/analytics/reports/{_seg(report_id)}") or {}


class _OmniIntel:
    """Intel from the sources you give (no web search of its own: none answers ``needs_sources``)."""

    def __init__(self, t: _Transport) -> None:
        self._t = t

    def news_scan(self, **fields: Any) -> Dict[str, Any]:
        """``topics``, ``sources``, ``locale``."""
        return self._t.json("POST", "/omnichannel/intel/news-scan", json_body=fields) or {}

    def competitor_compare(self, **fields: Any) -> Dict[str, Any]:
        """``competitors``, ``channels``."""
        return self._t.json("POST", "/omnichannel/intel/competitor-compare", json_body=fields) or {}

    def keyword_gap(self, **fields: Any) -> Dict[str, Any]:
        """``our_keywords``, ``competitor_keywords``, ``competitor_texts``, ``competitors``, ``our_texts``."""
        return self._t.json("POST", "/omnichannel/intel/keyword-gap", json_body=fields) or {}


class _OmniAds:
    """Ad plans: drafts and the owner's decision only. No ad platform is called and nothing is spent."""

    def __init__(self, t: _Transport) -> None:
        self._t = t

    def list(self, status: Optional[str] = None) -> Dict[str, Any]:
        return self._t.json("GET", "/omnichannel/ads", query={"status": status} if status else None) or {}

    def get(self, ad_id: str) -> Dict[str, Any]:
        return self._t.json("GET", f"/omnichannel/ads/{_seg(ad_id)}") or {}

    def draft_from_winner(self, **fields: Any) -> Dict[str, Any]:
        """``item_id``, ``platforms``, ``budget``, ``audience``, ``force``."""
        return self._t.json("POST", "/omnichannel/ads/draft-from-winner", json_body=fields) or {}

    def update(self, ad_id: str, version: int, **patch: Any) -> Dict[str, Any]:
        return self._t.json("PATCH", f"/omnichannel/ads/{_seg(ad_id)}", json_body={**patch, "version": version}) or {}

    def request_approval(self, ad_id: str) -> Dict[str, Any]:
        return self._t.json("POST", f"/omnichannel/ads/{_seg(ad_id)}/request-approval", json_body={}) or {}

    def approve_launch(self, ad_id: str, decision: str = "approve", version: Optional[int] = None, note: Optional[str] = None) -> Dict[str, Any]:
        """The key owner's decision (``"approve"`` or ``"reject"``). It records the decision only: nothing is launched or spent."""
        body = _given({"decision": decision, "version": version, "note": note})
        return self._t.json("POST", f"/omnichannel/ads/{_seg(ad_id)}/approve-launch", json_body=body) or {}


class Omnichannel:
    """ปลั๊กอินออมนิแชนแนล (omnichannel): channels, the 8-stage bridge and its jobs, items, analytics, intel, ad plans.

    Behind the owner's switch, off by default: every route but ``on()`` answers 404 until it is on. Nothing is
    posted or spent without the owner's yes: a paid post answers ``needs_confirmation`` with its credits first, and an
    ad plan is a draft that Khumly never launches. Answers are plain dicts (see the API reference).
    """

    def __init__(self, t: _Transport) -> None:
        self._t = t
        self.channels = _OmniChannels(t)
        self.jobs = _OmniJobs(t)
        self.items = _OmniItems(t)
        self.analytics = _OmniAnalytics(t)
        self.intel = _OmniIntel(t)
        self.ads = _OmniAds(t)

    def on(self) -> bool:
        """Whether the plugin is open to this account (the one route that answers while the switch is off)."""
        return (self._t.json("GET", "/omnichannel/on") or {}).get("on") is True

    def overview(self) -> Dict[str, Any]:
        return self._t.json("GET", "/omnichannel") or {}

    def about(self) -> Dict[str, Any]:
        """The stages, platforms, connector templates and dedupe method (no account data)."""
        return self._t.json("GET", "/omnichannel/about") or {}

    def prompt(self) -> Dict[str, Any]:
        """The orchestration prompt the assistant follows."""
        return self._t.json("GET", "/omnichannel/prompt") or {}

    def run_bridge(self, **fields: Any) -> Dict[str, Any]:
        """``channels`` (required), ``count_per_channel``, ``use_insights_from``, ``pause_at_stages``, ``include_ai_image_prompts`` …

        It stops at ``pause_at_stages`` (default: before anything is scheduled).
        """
        return self._t.json("POST", "/omnichannel/jobs/bridge", json_body=fields) or {}

    def dedupe_check(self, text: str, **fields: Any) -> Dict[str, Any]:
        """How close a text is to what the account already has (``channel``, ``workspace``, ``item_id``)."""
        return self._t.json("POST", "/omnichannel/dedupe/check", json_body={"text": text, **fields}) or {}

    def content_published(self, post_id: str, url: str, title: str, **fields: Any) -> Dict[str, Any]:
        """Hand over a published article (``summary``, ``locale``, ``keywords``): drafts are made, never posted."""
        return self._t.json("POST", "/omnichannel/events/content-published", json_body={"post_id": post_id, "url": url, "title": title, **fields}) or {}

    def calendar(self, campaign_id: str) -> Dict[str, Any]:
        return self._t.json("GET", f"/omnichannel/campaigns/{_seg(campaign_id)}/calendar") or {}


class _ContentJobs:
    def __init__(self, t: _Transport) -> None:
        self._t = t

    def list(self, status: Optional[str] = None, limit: Optional[int] = None) -> Dict[str, Any]:
        return self._t.json("GET", "/content/jobs", query={"status": status, "limit": limit}) or {}

    def get(self, job_id: str, since: Optional[int] = None) -> Dict[str, Any]:
        """``since``: only log lines after this time (ms)."""
        return self._t.json("GET", f"/content/jobs/{_seg(job_id)}", query={"since": since}) or {}

    def pause(self, job_id: str) -> Dict[str, Any]:
        return self._t.json("POST", f"/content/jobs/{_seg(job_id)}/pause", json_body={}) or {}

    def resume(self, job_id: str, *, from_stage: Optional[str] = None, accept_credits: Optional[int] = None, **fields: Any) -> Dict[str, Any]:
        """Also ``sources``, ``competitors``, ``allow_no_sources``, ``skip_media``."""
        body = _given({"from_stage": from_stage, "accept_credits": accept_credits, **fields})
        return self._t.json("POST", f"/content/jobs/{_seg(job_id)}/resume", json_body=body) or {}

    def rewind(self, job_id: str, to_stage: str, run: bool = False) -> Dict[str, Any]:
        return self._t.json("POST", f"/content/jobs/{_seg(job_id)}/rewind", json_body={"to_stage": to_stage, "run": run}) or {}

    def cancel(self, job_id: str) -> Dict[str, Any]:
        return self._t.json("POST", f"/content/jobs/{_seg(job_id)}/cancel", json_body={}) or {}

    def reset(self, job_id: str, scope: str = "stage", stage: Optional[str] = None, run: Optional[bool] = None) -> Dict[str, Any]:
        """``scope``: ``"stage"`` or ``"all"`` (``confirm`` = the job id is sent for you; the version before stays)."""
        body = _given({"scope": scope, "confirm": job_id, "stage": stage or None, "run": run})
        return self._t.json("POST", f"/content/jobs/{_seg(job_id)}/reset", json_body=body) or {}

    def retry(self, job_id: str) -> Dict[str, Any]:
        return self._t.json("POST", f"/content/jobs/{_seg(job_id)}/retry", json_body={}) or {}

    def add_sources(self, job_id: str, sources: Optional[List[Dict[str, Any]]] = None, competitors: Optional[List[Any]] = None) -> Dict[str, Any]:
        """Sources for a job waiting on them (``needs_sources``): it resumes."""
        return self._t.json("POST", f"/content/jobs/{_seg(job_id)}/sources", json_body=_given({"sources": sources, "competitors": competitors})) or {}


class _ContentPosts:
    def __init__(self, t: _Transport) -> None:
        self._t = t

    def list(self, **query: Any) -> Dict[str, Any]:
        """``status``, ``q``, ``locale``, ``include_deleted``, ``limit``."""
        return self._t.json("GET", "/content/posts", query=query) or {}

    def create(self, **fields: Any) -> Dict[str, Any]:
        return self._t.json("POST", "/content/posts", json_body=fields) or {}

    def get(self, post_id: str, version: Optional[int] = None) -> Dict[str, Any]:
        """The post (or an older ``version`` of it)."""
        return self._t.json("GET", f"/content/posts/{_seg(post_id)}", query={"version": version}) or {}

    def update(self, post_id: str, **fields: Any) -> Dict[str, Any]:
        """Pass ``expected_version`` for optimistic locking."""
        return self._t.json("PATCH", f"/content/posts/{_seg(post_id)}", json_body=fields) or {}

    def delete(self, post_id: str, mode: str = "soft", confirm: Optional[str] = None, purge: bool = False, expected_version: Optional[int] = None) -> Dict[str, Any]:
        """Soft delete (restorable), or ``mode="hard"`` with ``confirm`` = the post id; ``purge`` also drops the last snapshot."""
        q = _given({"mode": mode, "confirm": confirm, "purge": True if purge else None})
        return self._t.json("DELETE", f"/content/posts/{_seg(post_id)}", query=q, headers=_if_match(expected_version)) or {}

    def versions(self, post_id: str) -> Dict[str, Any]:
        return self._t.json("GET", f"/content/posts/{_seg(post_id)}/versions") or {}

    def rollback(self, post_id: str, version: int, expected_version: Optional[int] = None) -> Dict[str, Any]:
        return self._t.json("POST", f"/content/posts/{_seg(post_id)}/rollback/{_version(version)}", json_body={}, headers=_if_match(expected_version)) or {}

    def restore(self, post_id: str, expected_version: Optional[int] = None) -> Dict[str, Any]:
        """Bring back a soft-deleted post."""
        return self._t.json("POST", f"/content/posts/{_seg(post_id)}/restore", json_body={}, headers=_if_match(expected_version)) or {}


class _ContentBlocks:
    def __init__(self, t: _Transport) -> None:
        self._t = t

    def add(self, post_id: str, **fields: Any) -> Dict[str, Any]:
        """``block``, ``after_block_id``, ``position`` (``"start"`` | ``"end"``), ``expected_version``."""
        return self._t.json("POST", f"/content/posts/{_seg(post_id)}/blocks", json_body=fields) or {}

    def update(self, post_id: str, block_id: str, **fields: Any) -> Dict[str, Any]:
        """Fields, or ``instruction=...`` alone to have the block rewritten."""
        return self._t.json("PATCH", f"/content/posts/{_seg(post_id)}/blocks/{_seg(block_id)}", json_body=fields) or {}

    def regenerate(self, post_id: str, block_id: str, instruction: str = "", **fields: Any) -> Dict[str, Any]:
        return self._t.json("POST", f"/content/posts/{_seg(post_id)}/blocks/{_seg(block_id)}/regenerate", json_body={"instruction": instruction, **fields}) or {}

    def delete(self, post_id: str, block_id: str, item: Optional[int] = None, expected_version: Optional[int] = None) -> Dict[str, Any]:
        """The whole block, or ``item`` (from 1): one FAQ question, list item, step or table row."""
        return self._t.json("DELETE", f"/content/posts/{_seg(post_id)}/blocks/{_seg(block_id)}", query={"item": item}, headers=_if_match(expected_version)) or {}


class ContentStudio:
    """สตูดิโอคอนเทนต์ (Content studio: SEO · AEO · GEO · ASO): bridge jobs, posts as block documents, the 4-pillar audit, publish.

    Behind the owner's switch, off by default: every route but ``on()`` answers 404 until it is on. The hero image
    answers its price first (``needs_accept``) and is made only with ``accept_credits``; nothing is posted anywhere by
    itself. Optimistic locking: pass ``expected_version`` (a field, or an argument where there is no body).
    """

    def __init__(self, t: _Transport) -> None:
        self._t = t
        self.jobs = _ContentJobs(t)
        self.posts = _ContentPosts(t)
        self.blocks = _ContentBlocks(t)

    def on(self) -> bool:
        """Whether the studio is open to this account (the one route that answers while the switch is off)."""
        return (self._t.json("GET", "/content/on") or {}).get("on") is True

    def overview(self) -> Dict[str, Any]:
        return self._t.json("GET", "/content") or {}

    def run_bridge(self, topic: str, **fields: Any) -> Dict[str, Any]:
        """``locales``, ``sources``, ``aso_target_app_id``, ``pause_at_stages``, ``action``, ``at``, ``media``, ``publish``."""
        return self._t.json("POST", "/content/jobs/bridge", json_body={"topic": topic, **fields}) or {}

    def research(self, **fields: Any) -> Dict[str, Any]:
        return self._t.json("POST", "/content/research", json_body=fields) or {}

    def serp_gap(self, **fields: Any) -> Dict[str, Any]:
        """``topic``, ``competitors``, ``locale``."""
        return self._t.json("POST", "/content/serp-gap", json_body=fields) or {}

    def outline(self, **fields: Any) -> Dict[str, Any]:
        return self._t.json("POST", "/content/outline", json_body=fields) or {}

    def site_graph(self) -> Dict[str, Any]:
        return self._t.json("GET", "/content/site-graph") or {}

    def outbox(self) -> Dict[str, Any]:
        """The ``content.published`` events and their delivery."""
        return self._t.json("GET", "/content/outbox") or {}

    def update_meta(self, post_id: str, **fields: Any) -> Dict[str, Any]:
        return self._t.json("PATCH", f"/content/posts/{_seg(post_id)}/meta", json_body=fields) or {}

    def upsert_schema(self, post_id: str, type: Optional[str], payload: Dict[str, Any], schema_id: Optional[str] = None, **fields: Any) -> Dict[str, Any]:
        """With ``schema_id`` that JSON-LD schema is changed (PATCH), without it one is added (POST)."""
        body = _given({"type": type or None, "payload": payload, **fields})
        if schema_id:
            return self._t.json("PATCH", f"/content/posts/{_seg(post_id)}/schemas/{_seg(schema_id)}", json_body=body) or {}
        return self._t.json("POST", f"/content/posts/{_seg(post_id)}/schemas", json_body=body) or {}

    def delete_schema(self, post_id: str, schema_id: str, expected_version: Optional[int] = None) -> Dict[str, Any]:
        return self._t.json("DELETE", f"/content/posts/{_seg(post_id)}/schemas/{_seg(schema_id)}", headers=_if_match(expected_version)) or {}

    def sync_links(self, post_id: str, **fields: Any) -> Dict[str, Any]:
        """``links``, ``auto``."""
        return self._t.json("POST", f"/content/posts/{_seg(post_id)}/internal-links/sync", json_body=fields) or {}

    def attach_aso(self, post_id: str, **fields: Any) -> Dict[str, Any]:
        """``app_id``, ``store_keywords``, ``app_link``, ``title``, ``body``."""
        return self._t.json("POST", f"/content/posts/{_seg(post_id)}/aso", json_body=fields) or {}

    def audit(self, post_id: str, pillars: Optional[List[str]] = None) -> Dict[str, Any]:
        """The 4-pillar audit (all pillars, or the ones named)."""
        return self._t.json("POST", f"/content/posts/{_seg(post_id)}/audit", json_body={"pillars": pillars} if pillars else {}) or {}

    def generate_media(self, post_id: str, accept_credits: Optional[int] = None, **fields: Any) -> Dict[str, Any]:
        """The hero image: without ``accept_credits`` it answers the price (``needs_accept``); with it, it starts."""
        body = _given({**fields, "accept_credits": accept_credits})
        return self._t.json("POST", f"/content/posts/{_seg(post_id)}/media/generate", json_body=body) or {}

    def replace_media(self, post_id: str, url: str, alt: str, block_id: Optional[str] = None, **fields: Any) -> Dict[str, Any]:
        """Your own image: in place of a media block (``block_id``), or as the hero."""
        body = {"url": url, "alt": alt, **fields}
        if block_id:
            return self._t.json("PUT", f"/content/posts/{_seg(post_id)}/media/{_seg(block_id)}", json_body=body) or {}
        return self._t.json("POST", f"/content/posts/{_seg(post_id)}/media", json_body=body) or {}

    def publish(self, post_id: str, target: Optional[str] = None, ping_indexnow: bool = False, generate_syndication: bool = False, **fields: Any) -> Dict[str, Any]:
        """``target``: ``"export"`` or ``"khumly_blog"``; also ``site_base``, ``at``, ``expected_version``. Refused below the audit gate."""
        body = {**fields, "ping_indexnow": ping_indexnow, "generate_syndication": generate_syndication, **({"target": target} if target else {})}
        return self._t.json("POST", f"/content/posts/{_seg(post_id)}/publish", json_body=body) or {}

    def unpublish(self, post_id: str, confirm: Optional[str] = None) -> Dict[str, Any]:
        """A live post needs ``confirm`` = its id."""
        return self._t.json("POST", f"/content/posts/{_seg(post_id)}/unpublish", json_body=_given({"confirm": confirm})) or {}

    def syndicate(self, post_id: str) -> Dict[str, Any]:
        """Make syndication drafts (text only, never posted)."""
        return self._t.json("POST", f"/content/posts/{_seg(post_id)}/syndication", json_body={}) or {}

    def get_syndication(self, post_id: str) -> Dict[str, Any]:
        return self._t.json("GET", f"/content/posts/{_seg(post_id)}/syndication") or {}

    def export(self, post_id: str, format: str = "all") -> Any:
        """The post as ``"html"``, ``"md"`` or ``"json"`` (text), or ``"all"`` (a dict)."""
        path = f"/content/posts/{_seg(post_id)}/export"
        if format == "all":
            return self._t.json("GET", path, query={"format": format}) or {}
        resp = self._t.open("GET", path, query={"format": format}, accept="*/*")
        try:
            raw = resp.read()
        except (socket.timeout, TimeoutError, OSError, HTTPException) as e:
            raise _transport_error(e) from None
        finally:
            resp.close()
        return raw.decode("utf-8")


class ChatCompletionStream:
    """Chat-completions chunks (dicts). ``session_id`` is known before the first chunk."""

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
        """chat.completions.create (the standard chat-completions format) on your agent. Returns the completion dict, or a ``ChatCompletionStream``."""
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


_MAX_PUBLISH_FILE = 100 * 1024 * 1024


class _PublishItems:
    def __init__(self, t: _Transport) -> None:
        self._t = t

    def list(self, **query: Any) -> Dict[str, Any]:
        """Filters: type, status, q, limit, offset."""
        return self._t.json("GET", "/publish/items", query={k: v for k, v in query.items() if v is not None}) or {}

    def create(self, type: str, title: str, **fields: Any) -> Dict[str, Any]:
        """A draft listing: type "digital" or "api" (plugins and games are built in the assistant's chat)."""
        return self._t.json("POST", "/publish/items", json_body={"type": type, "title": title, **fields}) or {}

    def get(self, item_id: str) -> Dict[str, Any]:
        return self._t.json("GET", f"/publish/items/{_seg(item_id)}") or {}

    def update(self, item_id: str, **patch: Any) -> Dict[str, Any]:
        return self._t.json("PATCH", f"/publish/items/{_seg(item_id)}", json_body=patch) or {}

    def set_plans(self, item_id: str, plans: List[Dict[str, Any]], **fields: Any) -> Dict[str, Any]:
        """Up to 6 plans (free, one_time, subscription, metered, pay_what_you_want)."""
        return self._t.json("PUT", f"/publish/items/{_seg(item_id)}/plans", json_body={"plans": plans, **fields}) or {}

    def set_api(self, item_id: str, **fields: Any) -> Dict[str, Any]:
        """An API listing's upstream (your server, called through the gateway)."""
        return self._t.json("PUT", f"/publish/items/{_seg(item_id)}/api", json_body=fields) or {}

    def add_version(self, item_id: str, version: str, files: List[Dict[str, Any]], changelog: Optional[str] = None, release: bool = False) -> Dict[str, Any]:
        """files: upload_file answers with a name each; the level-1 scan decides whether it is released now."""
        body: Dict[str, Any] = {"version": version, "files": files, "release": release}
        if changelog is not None:
            body["changelog"] = changelog
        return self._t.json("POST", f"/publish/items/{_seg(item_id)}/versions", json_body=body) or {}

    def release(self, item_id: str, version: str) -> Dict[str, Any]:
        """Release a version (releasing an older one rolls back)."""
        return self._t.json("POST", f"/publish/items/{_seg(item_id)}/versions/{_seg(version)}/release", json_body={}) or {}

    def publish(self, item_id: str, policy_version: str, accept_policy: bool = True) -> Dict[str, Any]:
        """List it for sale with the seller policy accepted (428 policy_required names the current version)."""
        return self._t.json("POST", f"/publish/items/{_seg(item_id)}/publish", json_body={"accept_policy": accept_policy, "policy_version": policy_version}) or {}

    def unpublish(self, item_id: str) -> Dict[str, Any]:
        return self._t.json("POST", f"/publish/items/{_seg(item_id)}/unpublish", json_body={}) or {}


class Publish:
    """Khumly Publish: sell digital files and APIs through your own storefront from outside.

    The key needs publish:write (publish:read to read only). Listing needs the seller policy accepted, a paid
    listing is reviewed first, and payout accounts and money stay in Khumly. 404 until Khumly opens it to the account.
    """

    def __init__(self, t: _Transport) -> None:
        self._t = t
        self.items = _PublishItems(t)

    def overview(self) -> Dict[str, Any]:
        return self._t.json("GET", "/publish") or {}

    def storefront(self) -> Dict[str, Any]:
        return self._t.json("GET", "/publish/storefront") or {}

    def update_storefront(self, **fields: Any) -> Dict[str, Any]:
        return self._t.json("PUT", "/publish/storefront", json_body=fields) or {}

    def upload_file(self, data: Union[bytes, bytearray, memoryview, str, "os.PathLike[str]", Any], filename: Optional[str] = None, mime: Optional[str] = None) -> Dict[str, Any]:
        """A file for a version (at most 100 MB): bytes, a path or a binary file object. Answers r2_key, sha256, bytes, content_type, name."""
        if isinstance(data, (str, os.PathLike)) and not isinstance(data, (bytes, bytearray)):
            path = os.fspath(data)
            filename = filename or os.path.basename(path)
            with open(path, "rb") as f:
                payload = f.read(_MAX_PUBLISH_FILE + 1)
        elif isinstance(data, (bytes, bytearray, memoryview)):
            payload = bytes(data)
        elif hasattr(data, "read"):
            payload = data.read(_MAX_PUBLISH_FILE + 1)
            filename = filename or os.path.basename(getattr(data, "name", "") or "") or None
        else:
            raise KhumlyError(0, "bad_request", "upload_file takes bytes, a path or a binary file object")
        if not payload:
            raise KhumlyError(0, "bad_request", "the file is empty")
        if len(payload) > _MAX_PUBLISH_FILE:
            raise KhumlyError(0, "too_large", "a file can be at most 100 MB")
        name = filename or "file"
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        ctype = mime or _MIME.get(ext) or "application/octet-stream"
        return self._t.json("POST", "/publish/files", data=payload, content_type=ctype, headers={"x-file-name": urllib.parse.quote(name, safe="")}, timeout=max(self._t.timeout, 600)) or {}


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
        self.flows = Flows(self._t)
        self.tools = Tools(self._t)
        self.plugins = Plugins(self._t)
        self.omnichannel = Omnichannel(self._t)
        """ปลั๊กอินออมนิแชนแนล: channels, the bridge, items, analytics, intel, ad plans (behind the owner's switch, off by default)."""
        self.content = ContentStudio(self._t)
        """สตูดิโอคอนเทนต์ (SEO · AEO · GEO · ASO): jobs, posts as blocks, audit, publish (behind the owner's switch, off by default)."""
        self.publish = Publish(self._t)
        """Khumly Publish: list digital files and APIs in your storefront from outside (key scope publish:write)."""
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

