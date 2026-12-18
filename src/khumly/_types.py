"""The Khumly Agent API v1 objects. Every object keeps the API's own dict in ``raw``."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Union

#: A message: plain text, or 1-20 blocks ``{"type": "text", "text": ...}`` / ``{"type": "image", "r2_key": ..., "mime": ...}``.
Content = Union[str, List[Dict[str, Any]]]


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
