"""Tests against a local HTTP server that stands in for the Khumly Agent API (run: python -m unittest discover -s tests)."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from khumly import (  # noqa: E402
    GROUP_SCOPES,
    DoneEvent,
    Khumly,
    KhumlyError,
    MessageResult,
    MyPlugins,
    PluginSearchResult,
    QueuedMessage,
    SSEDecoder,
    StoredEvent,
    TextEvent,
    Tool,
    ToolCallResult,
    __version__,
    iter_sse,
)

KEY = "khk_abcdefgh2345_" + "Xy12" * 10


class Req:
    def __init__(self, method: str, path: str, headers: Dict[str, str], body: bytes) -> None:
        u = urlparse(path)
        self.method = method
        self.path = u.path
        self.query = {k: v[0] for k, v in parse_qs(u.query).items()}
        self.headers = headers
        self.body = body

    @property
    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8")) if self.body else None


class Reply:
    def __init__(self, status: int = 200, body: Any = None, headers: Optional[Dict[str, str]] = None, chunks: Optional[List[bytes]] = None, delay: float = 0.0, drop: bool = False) -> None:
        self.drop = drop
        self.status = status
        self.headers = dict(headers or {})
        if chunks is None:
            raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
            self.headers.setdefault("content-type", "application/json")
            self.headers.setdefault("content-length", str(len(raw)))
            chunks = [raw]
        self.chunks = chunks
        self.delay = delay


def api_error(status: int, code: str, message: str, headers: Optional[Dict[str, str]] = None, **extra: Any) -> Reply:
    return Reply(status, {"error": {"code": code, "message": message, **extra}}, headers)


def cut(data: bytes, sizes: List[int]) -> List[bytes]:
    out, at, k = [], 0, 0
    while at < len(data):
        n = max(1, sizes[k % len(sizes)])
        out.append(data[at : at + n])
        at += n
        k += 1
    return out


def sse(text: str, sizes: Optional[List[int]] = None, headers: Optional[Dict[str, str]] = None) -> Reply:
    h = {"content-type": "text/event-stream", **(headers or {})}
    return Reply(200, headers=h, chunks=cut(text.encode("utf-8"), sizes or [7, 1, 13, 2, 64, 3]))


def frame(type_: str, data: Any) -> str:
    return f"event: {type_}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


class MockAPI:
    def __init__(self) -> None:
        self.calls: List[Req] = []
        self.handler: Callable[[Req, int], Reply] = lambda r, n: Reply(404, {"error": {"code": "not_found", "message": "no route"}})
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:  # quiet
                pass

            def _serve(self) -> None:
                n = int(self.headers.get("content-length") or 0)
                body = self.rfile.read(n) if n else b""
                req = Req(self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, body)
                api.calls.append(req)
                reply = api.handler(req, len(api.calls))
                if reply.drop:  # hang up without an answer
                    self.close_connection = True
                    return
                self.send_response(reply.status)
                for k, v in reply.headers.items():
                    self.send_header(k, v)
                self.end_headers()
                try:
                    for c in reply.chunks:
                        self.wfile.write(c)
                        self.wfile.flush()
                        if reply.delay:
                            time.sleep(reply.delay)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass

            do_GET = do_POST = do_PATCH = do_DELETE = _serve

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.api = MockAPI()
        self.client = Khumly(api_key=KEY, base_url=self.api.base_url, retry_base_delay=0.001, timeout=5)

    def tearDown(self) -> None:
        self.api.close()

    def route(self, fn: Callable[[Req, int], Reply]) -> None:
        self.api.handler = fn


class TestCalls(Base):
    def test_run(self) -> None:
        self.route(lambda r, n: Reply(200, {"session_id": "s1", "message_id": "m1", "state": "done", "output_text": "ยอดขายวันนี้ 12,400 บาท"}))
        r = self.client.run("สรุปยอดขายวันนี้", model="a/b", timeout=300)
        self.assertEqual((r.session_id, r.message_id, r.state, r.output_text, r.error), ("s1", "m1", "done", "ยอดขายวันนี้ 12,400 บาท", None))
        c = self.api.calls[0]
        self.assertEqual((c.method, c.path), ("POST", "/v1/run"))
        self.assertEqual(c.headers["authorization"], f"Bearer {KEY}")
        self.assertEqual(c.headers["content-type"], "application/json")
        self.assertEqual(c.json, {"input": "สรุปยอดขายวันนี้", "model": "a/b", "timeout": 300})

    def test_send_queued_and_wait(self) -> None:
        events = [{"seq": 15, "kind": "assistant/message", "body": {"data": {"message": {"content": [{"type": "reasoning", "text": "…"}, {"type": "text", "text": "สวัสดี"}]}}}, "at": 1}]
        self.route(lambda r, n: Reply(200, {"message_id": "m1", "session_id": "s1", "state": "done", "output_text": "สวัสดี", "events": events}) if r.json.get("wait") else Reply(202, {"message_id": "m0", "state": "queued"}))
        q = self.client.sessions.send("s1", "hello")
        self.assertIsInstance(q, QueuedMessage)
        self.assertEqual(q.message_id, "m0")
        r = self.client.sessions.send("s1", [{"type": "text", "text": "hello"}], wait=30)
        self.assertIsInstance(r, MessageResult)
        self.assertEqual(r.output_text, "สวัสดี")
        self.assertEqual(r.events[0].text, "สวัสดี")
        self.assertEqual(self.api.calls[1].json, {"content": [{"type": "text", "text": "hello"}], "wait": 30})
        self.assertEqual(self.api.calls[1].path, "/v1/sessions/s1/messages")

    def test_timeout_carries_message_id(self) -> None:
        self.route(lambda r, n: api_error(504, "timeout", "still running", message_id="m7"))
        with self.assertRaises(KhumlyError) as cm:
            self.client.sessions.send("s1", "long job", wait=True)
        e = cm.exception
        self.assertEqual((e.status, e.code, e.message_id), (504, "timeout", "m7"))
        self.assertEqual(len(self.api.calls), 1)

    def test_retry_429_then_503_then_ok(self) -> None:
        def h(r: Req, n: int) -> Reply:
            if n == 1:
                return api_error(429, "rate_limited", "slow down", {"retry-after": "0"})
            if n == 2:
                return api_error(503, "agent_unavailable", "waking")
            return Reply(200, {"data": [{"id": "a/b", "name": "B", "vision": True, "reasoning": False}]})

        self.route(h)
        models = self.client.models()
        self.assertEqual(len(self.api.calls), 3)
        self.assertEqual((models[0].id, models[0].vision), ("a/b", True))

    def test_retries_stop(self) -> None:
        self.route(lambda r, n: api_error(503, "agent_unavailable", "not in time", {"retry-after": "0"}))
        with self.assertRaises(KhumlyError) as cm:
            self.client.me()
        self.assertEqual((cm.exception.code, cm.exception.retry_after), ("agent_unavailable", 0))
        self.assertEqual(len(self.api.calls), 4)

    def test_long_retry_after_fails_at_once(self) -> None:
        self.route(lambda r, n: api_error(429, "rate_limited", "x", {"retry-after": "120"}))
        with self.assertRaises(KhumlyError) as cm:
            self.client.me()
        self.assertEqual(cm.exception.retry_after, 120)
        self.assertEqual(len(self.api.calls), 1)

    def test_errors_not_retried(self) -> None:
        self.route(lambda r, n: api_error(403, "forbidden", "scope files missing") if n == 1 else Reply(502, b"<html>bad gateway</html>", {"content-type": "text/html"}))
        with self.assertRaises(KhumlyError) as cm:
            self.client.files.list()
        self.assertEqual((cm.exception.status, cm.exception.code, cm.exception.message), (403, "forbidden", "scope files missing"))
        with self.assertRaises(KhumlyError) as cm:
            self.client.me()
        self.assertEqual((cm.exception.status, cm.exception.code), (502, "server_error"))
        self.assertIn("bad gateway", cm.exception.message)
        self.assertEqual(len(self.api.calls), 2)

    def test_network_error(self) -> None:
        self.route(lambda r, n: Reply(drop=True))
        with self.assertRaises(KhumlyError) as cm:
            self.client.me()
        self.assertEqual((cm.exception.status, cm.exception.code), (0, "network_error"))
        self.assertEqual(len(self.api.calls), 4)  # reads are retried
        self.api.calls.clear()
        with self.assertRaises(KhumlyError):
            self.client.run("x")
        self.assertEqual(len(self.api.calls), 1)  # sends are not

    def test_resources(self) -> None:
        session = {"id": "s 1", "title": "t", "model": "m", "created_at": 1, "updated_at": 2, "revision": 0, "archived": False, "started": False}

        def h(r: Req, n: int) -> Reply:
            p, m = r.path, r.method
            if p.endswith("/sessions") and m == "GET":
                return Reply(200, {"sessions": [session], "next": "c2"})
            if p.endswith("/sessions") and m == "POST":
                return Reply(201, {"session": session})
            if "/events" in p:
                return Reply(200, {"events": [{"seq": 41, "kind": "turn/end", "body": {}, "at": 1}], "revision": 42})
            if p.endswith("/stop"):
                return Reply(200, {"stopped": True})
            if "/sessions/" in p:
                return Reply(200, {"ok": True} if m == "DELETE" else {"session": {**session, **(r.json or {})}})
            if p.endswith("/approvals"):
                return Reply(200, {"approvals": [{"approval_id": "a1", "session_id": "s", "body": {"kind": "approval", "tool_name": "pwsh"}, "at": 1}]})
            if "/approvals/" in p:
                return Reply(200, {"ok": True})
            if p.endswith("/schedules") and m == "GET":
                return Reply(200, {"schedules": [{"id": "j1", "kind": "daily", "time": "08:00", "days": []}]})
            if p.endswith("/run"):
                return Reply(202, {"session_id": "s2", "message_id": "m2"})
            if "/schedules" in p:
                return Reply(200, {"ok": True} if m == "DELETE" else {"schedule": {"id": "j1", **(r.json or {})}})
            if p.endswith("/me"):
                return Reply(200, {"user_id": "u1", "key": {"id": "abcdefgh2345", "name": "ERP", "scopes": ["chat"]}, "brain": "ready", "models": [{"id": "a/b", "name": "B"}]})
            return api_error(404, "not_found", p)

        self.route(h)
        k = self.client
        page = k.sessions.list(limit=5)
        self.assertEqual((page.sessions[0].id, page.next), ("s 1", "c2"))
        self.assertEqual(self.api.calls[-1].query, {"limit": "5"})
        self.assertEqual(k.sessions.create(title="ERP").id, "s 1")
        self.assertEqual(k.sessions.get("s 1").title, "t")
        self.assertEqual(self.api.calls[-1].path, "/v1/sessions/s%201")
        self.assertTrue(k.sessions.update("s 1", archived=True).archived)
        ev = k.sessions.events("s1", after=40, limit=10)
        self.assertEqual((ev.revision, ev.events[0].seq), (42, 41))
        self.assertEqual(self.api.calls[-1].query, {"after": "40", "limit": "10"})
        self.assertTrue(k.sessions.stop("s1"))
        self.assertIsNone(k.sessions.delete("s1"))
        self.assertEqual(k.approvals.list()[0].body["tool_name"], "pwsh")
        k.approvals.answer("a1", "allowed-once")
        self.assertEqual(self.api.calls[-1].json, {"decision": "allowed-once"})
        self.assertEqual(k.schedules.list()[0].time, "08:00")
        made = k.schedules.create(name="เช้า", prompt="สรุปยอด", kind="daily", time="08:00")
        self.assertEqual((made.name, made.kind), ("เช้า", "daily"))
        self.assertTrue(k.schedules.update("j1", paused=True).paused)
        self.assertEqual(self.api.calls[-1].method, "PATCH")
        self.assertEqual(k.schedules.run("j1")["message_id"], "m2")
        self.assertIsNone(k.schedules.delete("j1"))
        me = k.me()
        self.assertEqual((me.user_id, me.brain, me.key["scopes"], me.models[0].id), ("u1", "ready", ["chat"], "a/b"))

    def test_files(self) -> None:
        def h(r: Req, n: int) -> Reply:
            if r.path.endswith("/uploads"):
                return Reply(201, {"r2_key": "uploads/u/abc", "mime": r.headers.get("content-type"), "size": len(r.body)})
            if r.path.endswith("/files"):
                return Reply(200, {"files": [{"path": "workspace/a.csv", "size": 3, "mtime": 1, "dir": False}], "next": None})
            return Reply(200, b"\x01\x02\x03", {"content-type": "text/csv; charset=utf-8", "content-disposition": "attachment; filename*=UTF-8''%E0%B8%A2%E0%B8%AD%E0%B8%94.csv"})

        self.route(h)
        up = self.client.files.upload(b"\x89PNG", filename="photo.PNG")
        self.assertEqual((up.mime, up.size), ("image/png", 4))
        self.assertEqual(self.api.calls[0].body, b"\x89PNG")
        self.assertEqual(up.as_image(), {"type": "image", "r2_key": "uploads/u/abc", "mime": "image/png"})
        with self.assertRaises(KhumlyError) as cm:
            self.client.files.upload(b"")
        self.assertEqual(cm.exception.code, "bad_request")
        self.assertEqual(self.client.files.list(limit=1).files[0].path, "workspace/a.csv")
        f = self.client.files.download("workspace/ยอด.csv")
        self.assertEqual((f.filename, f.content), ("ยอด.csv", b"\x01\x02\x03"))
        self.assertEqual(self.api.calls[-1].query, {"path": "workspace/ยอด.csv"})

    def test_key_never_shown(self) -> None:
        secret = KEY[17:]
        self.assertNotIn(secret, repr(self.client))
        self.assertNotIn(secret, str(vars(self.client)))
        self.assertEqual(self.client.key_hint, "khk_abcdefgh2345_…")
        self.route(lambda r, n: api_error(401, "unauthorized", "bad key"))
        with self.assertRaises(KhumlyError) as cm:
            self.client.me()
        self.assertNotIn(secret, repr(cm.exception) + str(cm.exception))

    def test_missing_key(self) -> None:
        old = os.environ.pop("KHUMLY_API_KEY", None)
        try:
            with self.assertRaises(KhumlyError) as cm:
                Khumly()
            self.assertIn("KHUMLY_API_KEY", cm.exception.message)
            os.environ["KHUMLY_API_KEY"] = KEY + "\n"
            self.assertEqual(Khumly().key_hint, "khk_abcdefgh2345_…")
        finally:
            os.environ.pop("KHUMLY_API_KEY", None)
            if old is not None:
                os.environ["KHUMLY_API_KEY"] = old


TOOL = {
    "object": "tool",
    "name": "book_status",
    "title": "Book status",
    "description": "Where a book is",
    "input_schema": {"type": "object", "properties": {"book_id": {"type": "string"}}, "required": ["book_id"]},
    "annotations": {"readOnlyHint": True},
    "group": "books",
    "scope": "books:read",
    "credits": "estimate_first",
}


class TestTools(Base):
    def test_list_and_get(self) -> None:
        self.route(lambda r, n: Reply(200, {"object": "list", "data": [TOOL]}) if r.path.endswith("/tools") else Reply(200, TOOL))
        tools = self.client.tools.list()
        self.assertEqual(len(tools), 1)
        t = tools[0]
        self.assertIsInstance(t, Tool)
        self.assertEqual((t.name, t.group, t.scope, t.credits, t.read_only), ("book_status", "books", "books:read", "estimate_first", True))
        self.assertEqual(t.input_schema["required"], ["book_id"])
        self.assertEqual(t.raw, TOOL)
        self.assertEqual((self.api.calls[0].method, self.api.calls[0].path), ("GET", "/v1/tools"))
        self.assertEqual(self.api.calls[0].headers["authorization"], f"Bearer {KEY}")
        self.assertEqual(self.client.tools.get("book_status").title, "Book status")
        self.assertEqual(self.api.calls[1].path, "/v1/tools/book_status")
        with self.assertRaises(KhumlyError) as cm:
            self.client.tools.get("")
        self.assertEqual(cm.exception.code, "bad_request")
        self.assertEqual(len(self.api.calls), 2)

    def test_call_answer_and_refusal(self) -> None:
        def h(r: Req, n: int) -> Reply:
            if n == 1:
                return Reply(200, {"result": {"book_id": "b1", "state": "writing"}, "is_error": False})
            return Reply(200, {"result": "Accept the price first: 3.20 USD", "is_error": True})

        self.route(h)
        ok = self.client.tools.call("book_status", {"book_id": "b1"})
        self.assertIsInstance(ok, ToolCallResult)
        self.assertEqual((ok.result, ok.is_error), ({"book_id": "b1", "state": "writing"}, False))
        c = self.api.calls[0]
        self.assertEqual((c.method, c.path), ("POST", "/v1/tools/book_status/call"))
        self.assertEqual(c.headers["content-type"], "application/json")
        self.assertEqual(c.json, {"arguments": {"book_id": "b1"}})
        refused = self.client.tools.call("book_start")
        self.assertEqual((refused.result, refused.is_error), ("Accept the price first: 3.20 USD", True))
        self.assertEqual(self.api.calls[1].json, {"arguments": {}})

    def test_call_errors(self) -> None:
        def h(r: Req, n: int) -> Reply:
            if n == 1:
                return api_error(403, "forbidden", 'this key does not have the "books:write" scope', required_scope="books:write")
            if n == 2:
                return api_error(404, "not_found", "no tool nope for this key")
            return api_error(413, "too_large", "arguments are too large (max 60000 characters)")

        self.route(h)
        with self.assertRaises(KhumlyError) as cm:
            self.client.tools.call("book_start", {"title": "x"})
        self.assertEqual((cm.exception.status, cm.exception.code, cm.exception.required_scope), (403, "forbidden", "books:write"))
        with self.assertRaises(KhumlyError) as cm:
            self.client.tools.get("nope")
        self.assertEqual((cm.exception.status, cm.exception.code, cm.exception.required_scope), (404, "not_found", None))
        with self.assertRaises(KhumlyError) as cm:
            self.client.tools.call("book_build", {"big": "x"})
        self.assertEqual((cm.exception.status, cm.exception.code), (413, "too_large"))
        self.assertEqual(len(self.api.calls), 3)  # none retried

    def test_call_budget_is_retried(self) -> None:
        self.route(lambda r, n: api_error(429, "rate_limited", "too many tool calls with this key this minute", {"retry-after": "0"}) if n == 1 else Reply(200, {"result": [], "is_error": False}))
        r = self.client.tools.call("flows_list")
        self.assertEqual((r.result, r.is_error), ([], False))
        self.assertEqual(len(self.api.calls), 2)

    def test_plugins_search_and_mine(self) -> None:
        hits = {
            "mode_used": "words",
            "places": {"khumly": "on", "market": "on", "world": "off"},
            "items": [
                {"ref": "khumly:find_deals", "title": "Find deals", "what": "Deals near you", "from": "khumly", "kind": "tool", "publisher": "Khumly", "offer": "included with Khumly"},
                {"ref": "world:wl_1", "title": "PDF", "what": "PDFs", "from": "world", "kind": "mcp", "publisher": "x", "offer": "free", "check": "passed level 1", "works_on": ["desktop"], "needs_account": False, "can_add": True},
            ],
        }
        mine = {"skills": [{"ref": "khumly:find_deals", "title": "Find deals", "calls": 4}], "plugins": [{"ref": "market:shop.pdf", "title": "PDF", "on": True, "source": "free", "calls": 2}]}

        def h(r: Req, n: int) -> Reply:
            if r.path.endswith("/mine"):
                return Reply(200, {"result": mine, "is_error": False})
            if r.query.get("q") == "nothing":
                return Reply(200, {"result": "This account has no assistant yet.", "is_error": True})
            return Reply(200, {"result": hits, "is_error": False})

        self.route(h)
        r = self.client.plugins.search("  make a PDF invoice ", limit=5, free=True, from_=["khumly", "market"], mode="meaning")
        self.assertFalse(r.is_error)
        self.assertIsInstance(r.result, PluginSearchResult)
        self.assertEqual([x.ref for x in r.result.items], ["khumly:find_deals", "world:wl_1"])
        self.assertEqual((r.result.items[0].from_, r.result.items[1].can_add, r.result.items[1].works_on), ("khumly", True, ["desktop"]))
        self.assertEqual(r.result.places["world"], "off")
        c = self.api.calls[0]
        self.assertEqual((c.method, c.path), ("GET", "/v1/plugins/search"))
        self.assertEqual(c.query, {"q": "make a PDF invoice", "limit": "5", "free": "true", "from": "khumly,market", "mode": "meaning"})
        self.client.plugins.search("แปลงไฟล์เสียงเป็นข้อความ", from_="world")
        self.assertEqual(self.api.calls[1].query, {"q": "แปลงไฟล์เสียงเป็นข้อความ", "from": "world"})
        refused = self.client.plugins.search("nothing")
        self.assertEqual((refused.is_error, refused.result), (True, "This account has no assistant yet."))
        with self.assertRaises(KhumlyError) as cm:
            self.client.plugins.search("  ")
        self.assertEqual((cm.exception.code, cm.exception.status), ("bad_request", 0))
        self.assertEqual(len(self.api.calls), 3)
        m = self.client.plugins.mine()
        self.assertIsInstance(m.result, MyPlugins)
        self.assertEqual((m.result.plugins[0].ref, m.result.plugins[0].on, m.result.plugins[0].calls), ("market:shop.pdf", True, 2))
        self.assertEqual((m.result.skills[0].ref, m.result.skills[0].calls), ("khumly:find_deals", 4))
        self.assertEqual((self.api.calls[-1].method, self.api.calls[-1].path), ("GET", "/v1/plugins/mine"))

    def test_version_and_scopes(self) -> None:
        self.assertEqual(__version__, "0.2.0")
        with open(os.path.join(os.path.dirname(__file__), "..", "pyproject.toml"), encoding="utf-8") as f:
            self.assertIn('version = "0.2.0"', f.read())
        self.route(lambda r, n: Reply(200, {"object": "list", "data": []}))
        self.assertEqual(self.client.tools.list(), [])
        self.assertEqual(self.api.calls[0].headers["x-khumly-sdk"], "python/0.2.0")
        self.assertEqual(self.api.calls[0].headers["user-agent"], "khumly-python/0.2.0")
        self.assertIn("books:write", GROUP_SCOPES)
        self.assertNotIn("plugins:write", GROUP_SCOPES)


S, M = "sess-1", "msg-1"
TURN = (
    ": ping\n\n"
    + frame("message", {"session_id": S, "message_id": M, "state": "queued"})
    + frame("brain", {"state": "waking"})
    + frame("message", {"session_id": S, "message_id": M, "state": "leased"})
    + frame("status", {"session_id": S, "status": "running"})
    + frame("event", {"session_id": S, "seq": 14, "kind": "turn/start", "body": {"type": "turn/start", "data": {"turn": 1}}, "at": 1})
    + frame("future-thing", {"x": 1})
    + frame("approval", {"session_id": S, "approval_id": "a1", "body": {"kind": "approval", "tool_name": "pwsh"}})
    + frame("text", {"session_id": S, "text": "ยอดขายวันนี้\nรวม 12,400 บาท", "turn": 1, "step": 1})
    + frame("status", {"session_id": S, "status": "idle"})
    + frame("done", {"session_id": S, "message_id": M, "state": "done", "output_text": "ยอดขายวันนี้\nรวม 12,400 บาท"})
    + frame("text", {"session_id": S, "text": "never read", "turn": 2, "step": 1})
)


class TestStreams(Base):
    def test_send_stream_odd_splits(self) -> None:
        for sizes in ([1], [3, 1, 2], [100000]):
            self.api.calls.clear()
            self.route(lambda r, n, sizes=sizes: sse(TURN, sizes))
            types, text, done = [], "", None
            for ev in self.client.sessions.send_stream(S, "สรุปยอดขายวันนี้"):
                types.append(ev.type)
                if isinstance(ev, TextEvent):
                    text += ev.text
                if isinstance(ev, DoneEvent):
                    done = ev
            self.assertEqual(types, ["message", "brain", "message", "status", "event", "approval", "text", "status", "done"])
            self.assertEqual(text, "ยอดขายวันนี้\nรวม 12,400 บาท")
            self.assertIsNotNone(done)
            self.assertEqual(done.output_text, text)  # type: ignore[union-attr]
            self.assertEqual(self.api.calls[0].json, {"content": "สรุปยอดขายวันนี้", "stream": True})
            self.assertEqual(self.api.calls[0].headers["accept"], "text/event-stream")

    def test_stream_error_event(self) -> None:
        body = frame("message", {"session_id": S, "message_id": M, "state": "queued"}) + frame("error", {"code": "agent_unavailable", "message": "the brain did not start in time"})
        self.route(lambda r, n: sse(body))
        seen = []
        with self.assertRaises(KhumlyError) as cm:
            for ev in self.client.sessions.send_stream(S, "x"):
                seen.append(ev.type)
        self.assertEqual((cm.exception.code, cm.exception.status), ("agent_unavailable", 503))
        self.assertEqual(seen, ["message"])

    def test_stream_cut(self) -> None:
        body = frame("message", {"session_id": S, "message_id": M, "state": "queued"}) + frame("text", {"session_id": S, "text": "half", "turn": 1, "step": 1})
        self.route(lambda r, n: sse(body))
        with self.assertRaises(KhumlyError) as cm:
            for _ in self.client.sessions.send_stream(S, "x"):
                pass
        self.assertEqual((cm.exception.code, cm.exception.message_id, cm.exception.session_id), ("stream_interrupted", M, S))

    def test_session_stream_reconnects(self) -> None:
        def ev(seq: int) -> str:
            return frame("event", {"session_id": S, "seq": seq, "kind": "tool/call", "body": {"type": "tool/call", "seq": seq}, "at": seq})

        def h(r: Req, n: int) -> Reply:
            if n == 1:
                return sse(ev(5) + ev(6))
            if n == 2:
                return api_error(503, "agent_unavailable", "busy", {"retry-after": "0"})
            return sse(ev(6) + ev(7) + frame("status", {"session_id": S, "status": "idle"}))

        self.route(h)
        seqs = []
        with self.client.sessions.stream(S, after=4) as events:
            for e in events:
                if isinstance(e, StoredEvent):
                    seqs.append(e.seq)
                if e.type == "status":
                    break
        self.assertEqual(seqs, [5, 6, 7])
        self.assertEqual(self.api.calls[0].query, {"after": "4"})
        self.assertEqual(self.api.calls[-1].query, {"after": "6"})
        self.assertEqual(self.api.calls[0].path, f"/v1/sessions/{S}/stream")

    def test_session_stream_no_reconnect(self) -> None:
        self.route(lambda r, n: sse(frame("status", {"session_id": S, "status": "idle"})))
        types = [e.type for e in self.client.sessions.stream(S, reconnect=False)]
        self.assertEqual(types, ["status"])
        self.assertEqual(len(self.api.calls), 1)

    def test_chat_completions(self) -> None:
        answer = {
            "id": "chatcmpl-1",
            "object": "chat.completion",
            "created": 1,
            "model": "khumly-agent",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "สวัสดีครับ"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "khumly": {"session_id": "s1", "message_id": "m1"},
        }

        def chunk(content: Optional[str], finish: Optional[str] = None) -> str:
            c: Dict[str, Any] = {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "khumly-agent", "choices": [{"index": 0, "delta": {"content": content} if content else {}}]}
            if finish:
                c["choices"][0]["finish_reason"] = finish
            return "data: " + json.dumps(c, ensure_ascii=False) + "\n\n"

        stream_body = ": ping\n\n" + chunk("ยอดขาย") + chunk("วันนี้") + chunk(None, "stop") + "data: [DONE]\n\n" + chunk("never")
        self.route(lambda r, n: sse(stream_body, [2, 5], {"x-khumly-session": "s42"}) if r.json.get("stream") else Reply(200, answer, {"x-khumly-session": "s1"}))
        r = self.client.chat.completions.create(model="khumly-agent", messages=[{"role": "user", "content": "สวัสดี"}])
        self.assertEqual(r["choices"][0]["message"]["content"], "สวัสดีครับ")
        self.assertNotIn("x-khumly-session", self.api.calls[0].headers)
        stream = self.client.chat.completions.create(messages=[{"role": "user", "content": "x"}], stream=True, session_id="s42")
        self.assertEqual(stream.session_id, "s42")
        text = "".join(c["choices"][0]["delta"].get("content") or "" for c in stream)
        self.assertEqual(text, "ยอดขายวันนี้")
        self.assertEqual(self.api.calls[1].headers["x-khumly-session"], "s42")
        self.assertTrue(self.api.calls[1].json["stream"])


FIXTURE = (
    "﻿: ping\r\n"
    "event: text\r\ndata: {\"text\":\"สวัสดีครับ\"}\r\n\r\n"
    "event: status\rdata:{\"status\":\"running\"}\r\r"
    "id: 42\nevent: event\ndata: {\"a\":1,\ndata: \"b\":\"ข\"}\nretry: 1500\nfoo: bar\n\n"
    "event: nodata\n\n"
    ": ping\n\n"
    "data: plain message\n\n"
    "event: done\ndata: {\"ok\":true}"
)
EXPECTED = [
    ("text", '{"text":"สวัสดีครับ"}', None, None),
    ("status", '{"status":"running"}', None, None),
    ("event", '{"a":1,\n"b":"ข"}', "42", 1500),
    ("message", "plain message", "42", None),
    ("done", '{"ok":true}', "42", None),
]


class TestSSE(unittest.TestCase):
    def _decode(self, parts: List[str]) -> List[Any]:
        d = SSEDecoder()
        out = []
        for p in parts:
            out.extend(d.push(p))
        out.extend(d.end())
        return [(m.event, m.data, m.id, m.retry) for m in out]

    def test_every_split(self) -> None:
        for i in range(len(FIXTURE) + 1):
            self.assertEqual(self._decode([FIXTURE[:i], FIXTURE[i:]]), EXPECTED, f"split at {i}")

    def test_char_by_char(self) -> None:
        parts: List[str] = []
        for ch in FIXTURE:
            parts += [ch, ""]
        self.assertEqual(self._decode(parts), EXPECTED)

    def test_bytes_split_inside_utf8(self) -> None:
        data = FIXTURE.encode("utf-8")
        for sizes in ([1], [2], [5, 1], [7, 2, 1, 11], [4096]):
            got = [(m.event, m.data, m.id, m.retry) for m in iter_sse(cut(data, sizes))]
            self.assertEqual(got, EXPECTED, f"sizes {sizes}")


if __name__ == "__main__":
    unittest.main()
