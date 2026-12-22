"""The Khumly Agent API v1 objects. Every object keeps the API's own dict in ``raw``."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Generic, List, Literal, Optional, TypeVar, Union

#: A message: plain text, or 1-20 blocks ``{"type": "text", "text": ...}`` / ``{"type": "image", "r2_key": ..., "mime": ...}``.
Content = Union[str, List[Dict[str, Any]]]

#: The groups of the assistant's own tools (``client.tools.list()``).
ToolGroup = Literal["flows", "books", "series", "audio", "games", "plugins"]
#: ``<group>:read`` for a group's read-only tools, ``<group>:write`` for the rest (write brings read).
GroupScope = Literal[
    "flows:read",
    "flows:write",
    "books:read",
    "books:write",
    "series:read",
    "series:write",
    "audio:read",
    "audio:write",
    "games:read",
    "games:write",
    "plugins:read",
]
#: What a key may do: the API's own routes (a new key has these four; ``flows`` also counts as ``flows:read`` and
#: ``flows:write``) and the tool groups. Keys may also carry ``mcp`` and ``mcp:<scope>`` for Khumly's MCP server.
Scope = Literal[
    "chat",
    "files",
    "schedules",
    "flows",
    "flows:read",
    "flows:write",
    "books:read",
    "books:write",
    "series:read",
    "series:write",
    "audio:read",
    "audio:write",
    "games:read",
    "games:write",
    "plugins:read",
]
#: The group scopes, in order.
GROUP_SCOPES = ("flows:read", "flows:write", "books:read", "books:write", "series:read", "series:write", "audio:read", "audio:write", "games:read", "games:write", "plugins:read")
#: How a tool is paid: never credits, credits as it uses them, or a price to accept before paid work starts.
CreditKind = Literal["free", "metered", "estimate_first"]

T = TypeVar("T")


def _s(v: Any, default: str = "") -> str:
    return v if isinstance(v, str) else default


def _opt_s(v: Any) -> Optional[str]:
    return v if isinstance(v, str) and v else None


def assistant_text(kind: str, body: Any) -> str:
    """The text blocks of an ``assistant/message`` event body, joined; "" for any other event."""
    if kind != "assistant/message" or not isinstance(body, dict):
        return ""
    data = body.get("data")
    message = data.get("message") if isinstance(data, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return ""
    return "".join(b["text"] for b in content if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))


@dataclass
class Model:
    id: str
    name: str
    vision: bool = False
    reasoning: bool = False
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Model":
        return cls(_s(d.get("id")), _s(d.get("name")), bool(d.get("vision")), bool(d.get("reasoning")), d)


@dataclass
class Me:
    user_id: str
    key: Dict[str, Any]
    brain: str
    models: List[Model]
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Me":
        models = [Model.from_dict(m) for m in d.get("models") or [] if isinstance(m, dict)]
        return cls(_s(d.get("user_id")), d.get("key") or {}, _s(d.get("brain")), models, d)


@dataclass
class Session:
    id: str
    title: str = ""
    model: str = ""
    created_at: int = 0
    updated_at: int = 0
    revision: int = 0
    archived: bool = False
    started: bool = False
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Session":
        return cls(
            _s(d.get("id")),
            _s(d.get("title")),
            _s(d.get("model")),
            int(d.get("created_at") or 0),
            int(d.get("updated_at") or 0),
            int(d.get("revision") or 0),
            bool(d.get("archived")),
            bool(d.get("started")),
            d,
        )


@dataclass
class SessionPage:
    sessions: List[Session]
    next: Optional[str] = None


@dataclass
class Event:
    """A stored session event: the runtime's own event, unchanged, in ``body``."""

    seq: int
    kind: str
    body: Dict[str, Any]
    at: int = 0

    @property
    def text(self) -> str:
        """The assistant text of an ``assistant/message`` event; "" otherwise."""
        return assistant_text(self.kind, self.body)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Event":
        body = d.get("body")
        return cls(int(d.get("seq") or 0), _s(d.get("kind")), body if isinstance(body, dict) else {}, int(d.get("at") or 0))


@dataclass
class EventPage:
    events: List[Event]
    revision: int = 0


@dataclass
class RunResult:
    session_id: str
    message_id: str
    state: str
    output_text: str
    error: Optional[str] = None


@dataclass
class QueuedMessage:
    message_id: str
    state: str = "queued"


@dataclass
class MessageResult:
    message_id: str
    session_id: str
    state: str
    output_text: str
    error: Optional[str] = None
    events: List[Event] = field(default_factory=list)


@dataclass
class Approval:
    approval_id: str
    session_id: str
    body: Dict[str, Any]
    at: int = 0

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Approval":
        body = d.get("body")
        return cls(_s(d.get("approval_id")), _s(d.get("session_id")), body if isinstance(body, dict) else {}, int(d.get("at") or 0))


@dataclass
class Upload:
    r2_key: str
    mime: str
    size: int = 0

    def as_image(self) -> Dict[str, Any]:
        """This upload as an image block for a message."""
        return {"type": "image", "r2_key": self.r2_key, "mime": self.mime}


@dataclass
class WorkspaceFile:
    path: str
    size: int = 0
    mtime: int = 0
    dir: bool = False


@dataclass
class FilePage:
    files: List[WorkspaceFile]
    next: Optional[str] = None


@dataclass
class DownloadedFile:
    filename: str
    content_type: str
    content: bytes = field(repr=False, default=b"")

    def save(self, path: Optional[str] = None) -> str:
        """Write the bytes to ``path`` (default: the file's own name). Returns the path."""
        target = path or self.filename
        with open(target, "wb") as f:
            f.write(self.content)
        return target


@dataclass
class Schedule:
    id: str
    name: str = ""
    prompt: str = ""
    kind: str = ""
    at: Optional[int] = None
    time: str = ""
    days: List[int] = field(default_factory=list)
    tz: str = ""
    target: str = "new"
    session_id: Optional[str] = None
    model: str = ""
    paused: bool = False
    status: str = ""
    next_at: Optional[int] = None
    last_status: str = ""
    last_error: Optional[str] = None
    runs: int = 0
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Schedule":
        return cls(
            id=_s(d.get("id")),
            name=_s(d.get("name")),
            prompt=_s(d.get("prompt")),
            kind=_s(d.get("kind")),
            at=d.get("at") if isinstance(d.get("at"), int) else None,
            time=_s(d.get("time")),
            days=[x for x in d.get("days") or [] if isinstance(x, int)],
            tz=_s(d.get("tz")),
            target=_s(d.get("target"), "new"),
            session_id=_opt_s(d.get("session_id")),
            model=_s(d.get("model")),
            paused=bool(d.get("paused")),
            status=_s(d.get("status")),
            next_at=d.get("next_at") if isinstance(d.get("next_at"), int) else None,
            last_status=_s(d.get("last_status")),
            last_error=_opt_s(d.get("last_error")),
            runs=int(d.get("runs") or 0),
            raw=d,
        )


# ─────────────────────────────── the assistant's tools ───────────────────────────────


def _opt_b(v: Any) -> Optional[bool]:
    return v if isinstance(v, bool) else None


def _int(v: Any) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


@dataclass
class Tool:
    """One of the assistant's own tools, the same definition the assistant uses in the app."""

    name: str
    title: str = ""
    #: What the tool does and how to call it (the assistant's own words, not always in English).
    description: str = ""
    #: JSON Schema of the ``arguments`` of ``tools.call``.
    input_schema: Dict[str, Any] = field(default_factory=dict, repr=False)
    annotations: Dict[str, Any] = field(default_factory=dict)
    group: str = ""
    #: The scope a call needs, for example ``books:read``.
    scope: str = ""
    #: ``free``, ``metered`` or ``estimate_first``.
    credits: str = ""
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def read_only(self) -> bool:
        return self.annotations.get("readOnlyHint") is True

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Tool":
        schema, ann = d.get("input_schema"), d.get("annotations")
        return cls(
            _s(d.get("name")),
            _s(d.get("title")),
            _s(d.get("description")),
            schema if isinstance(schema, dict) else {},
            ann if isinstance(ann, dict) else {},
            _s(d.get("group")),
            _s(d.get("scope")),
            _s(d.get("credits")),
            d,
        )


@dataclass
class ToolCallResult(Generic[T]):
    """What a tool answered. ``is_error``: the tool refused or failed (for example a price to accept first), and
    ``result`` is its message; a normal answer (HTTP 200), not a raised error."""

    result: Any
    is_error: bool = False
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, d: Any, parse: Any = None) -> "ToolCallResult[Any]":
        d = d if isinstance(d, dict) else {}
        is_error = d.get("is_error") is True
        result = d.get("result")
        if is_error:
            result = result if isinstance(result, str) else ("" if result is None else str(result))
        elif parse is not None and isinstance(result, dict):
            result = parse(result)
        return cls(result, is_error, d)


@dataclass
class PluginHit:
    """One hit of ``plugins.search``. ``from_`` is where it was found: ``khumly``, ``market`` or ``world``."""

    ref: str
    title: str = ""
    #: What it does.
    what: str = ""
    from_: str = ""
    kind: str = ""
    publisher: str = ""
    #: How it is had, in words: "free", "included with Khumly", "buy once, from 4.99 USD", …
    offer: str = ""
    page: Optional[str] = None
    #: Open-library hits: its level-1 check, where it works, whether it needs the user's own account, whether it can be added.
    check: Optional[str] = None
    works_on: List[str] = field(default_factory=list)
    needs_account: Optional[bool] = None
    can_add: Optional[bool] = None
    why_not: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "PluginHit":
        return cls(
            ref=_s(d.get("ref")),
            title=_s(d.get("title")),
            what=_s(d.get("what")),
            from_=_s(d.get("from")),
            kind=_s(d.get("kind")),
            publisher=_s(d.get("publisher")),
            offer=_s(d.get("offer")),
            page=_opt_s(d.get("page")),
            check=_opt_s(d.get("check")),
            works_on=[x for x in d.get("works_on") or [] if isinstance(x, str)],
            needs_account=_opt_b(d.get("needs_account")),
            can_add=_opt_b(d.get("can_add")),
            why_not=_opt_s(d.get("why_not")),
            raw=d,
        )


@dataclass
class PluginSearchResult:
    items: List[PluginHit]
    mode_used: str = "words"
    #: Whether each place answered: ``{"khumly": "on", "market": "on" | "failed", "world": "on" | "off" | "failed"}``.
    places: Dict[str, str] = field(default_factory=dict)
    #: Set when nothing matched.
    note: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "PluginSearchResult":
        places = d.get("places")
        return cls(
            [PluginHit.from_dict(h) for h in d.get("items") or [] if isinstance(h, dict)],
            _s(d.get("mode_used"), "words"),
            {k: v for k, v in places.items() if isinstance(v, str)} if isinstance(places, dict) else {},
            _opt_s(d.get("note")),
            d,
        )


@dataclass
class MyPlugin:
    """One plugin of the assistant's own library."""

    ref: str
    title: str = ""
    #: Added and turned on (and, for a marketplace plugin, the account's right still runs).
    on: bool = False
    #: How the account has it: free, bought, rented, subscribed, trial, …
    source: str = ""
    #: When the account's right ends (ISO time), if it does.
    until: Optional[str] = None
    #: The account's right has ended.
    ended: bool = False
    calls: int = 0
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "MyPlugin":
        return cls(_s(d.get("ref")), _s(d.get("title")), d.get("on") is True, _s(d.get("source")), _opt_s(d.get("until")), d.get("ended") is True, _int(d.get("calls")), d)


@dataclass
class PluginSkill:
    """One of the plugins the assistant uses most, from its own work."""

    ref: str
    title: str = ""
    calls: int = 0


@dataclass
class MyPlugins:
    """``plugins.mine``: the assistant's library, and its skills."""

    plugins: List[MyPlugin]
    skills: List[PluginSkill] = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "MyPlugins":
        return cls(
            [MyPlugin.from_dict(p) for p in d.get("plugins") or [] if isinstance(p, dict)],
            [PluginSkill(_s(k.get("ref")), _s(k.get("title")), _int(k.get("calls"))) for k in d.get("skills") or [] if isinstance(k, dict)],
            d,
        )


# ─────────────────────────────── stream events ───────────────────────────────


@dataclass
class StreamEvent:
    """One server-sent event. ``type`` is its name; ``data`` the API's dict. Subclasses add typed fields."""

    type: str
    data: Dict[str, Any] = field(repr=False, default_factory=dict)
    session_id: Optional[str] = None


@dataclass
class StoredEvent(StreamEvent):
    """``event``: a stored session event, live."""

    seq: int = 0
    kind: str = ""
    body: Dict[str, Any] = field(repr=False, default_factory=dict)
    at: int = 0

    @property
    def text(self) -> str:
        return assistant_text(self.kind, self.body)


@dataclass
class StatusEvent(StreamEvent):
    """``status``: the session is ``running`` or ``idle``."""

    status: str = ""


@dataclass
class TextEvent(StreamEvent):
    """``text``: assistant text, for display."""

    text: str = ""
    turn: int = 0
    step: int = 0


@dataclass
class ApprovalEvent(StreamEvent):
    """``approval``: a new question (no ``decision``) or one that was answered or withdrawn."""

    approval_id: str = ""
    body: Dict[str, Any] = field(default_factory=dict)
    decision: Optional[str] = None


@dataclass
class MessageEvent(StreamEvent):
    """``message``: a message's queue state (queued, leased, done, failed)."""

    message_id: str = ""
    state: str = ""
    error: Optional[str] = None


@dataclass
class BrainEvent(StreamEvent):
    """``brain``: the agent's state (sleeping, waking, ready, queued)."""

    state: str = ""
    queue_position: Optional[int] = None


@dataclass
class DoneEvent(StreamEvent):
    """``done``: this message's turn ended (message streams only; the stream then ends)."""

    message_id: str = ""
    state: str = ""
    output_text: str = ""
    error: Optional[str] = None


def stream_event(type_: str, d: Dict[str, Any]) -> Optional[StreamEvent]:
    sid = _opt_s(d.get("session_id"))
    if type_ == "event":
        body = d.get("body")
        return StoredEvent(type_, d, sid, int(d.get("seq") or 0), _s(d.get("kind")), body if isinstance(body, dict) else {}, int(d.get("at") or 0))
    if type_ == "status":
        return StatusEvent(type_, d, sid, _s(d.get("status")))
    if type_ == "text":
        return TextEvent(type_, d, sid, _s(d.get("text")), int(d.get("turn") or 0), int(d.get("step") or 0))
    if type_ == "approval":
        body = d.get("body")
        return ApprovalEvent(type_, d, sid, _s(d.get("approval_id")), body if isinstance(body, dict) else {}, _opt_s(d.get("decision")))
    if type_ == "message":
        return MessageEvent(type_, d, sid, _s(d.get("message_id")), _s(d.get("state")), _opt_s(d.get("error")))
    if type_ == "brain":
        qp = d.get("queue_position")
        return BrainEvent(type_, d, sid, _s(d.get("state")), qp if isinstance(qp, int) else None)
    if type_ == "done":
        return DoneEvent(type_, d, sid, _s(d.get("message_id")), _s(d.get("state")), _s(d.get("output_text")), _opt_s(d.get("error")))
    return None
