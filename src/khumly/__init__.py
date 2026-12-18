"""Khumly Agent API: your Khumly AI agent inside any system.

    from khumly import Khumly

    client = Khumly()  # reads KHUMLY_API_KEY
    print(client.run("สรุปยอดขายวันนี้").output_text)
"""

from ._client import DEFAULT_BASE_URL, ChatCompletionStream, EventStream, Khumly
from ._errors import KhumlyError
from ._sse import SSEDecoder, SSEMessage, iter_sse
from ._types import (
    Approval,
    ApprovalEvent,
    BrainEvent,
    Content,
    DoneEvent,
    DownloadedFile,
    Event,
    EventPage,
    FilePage,
    Me,
    MessageEvent,
    MessageResult,
    Model,
    QueuedMessage,
    RunResult,
    Schedule,
    Session,
    SessionPage,
    StatusEvent,
    StoredEvent,
    StreamEvent,
    TextEvent,
    Upload,
    WorkspaceFile,
    assistant_text,
)
from ._version import __version__

__all__ = [
    "DEFAULT_BASE_URL",
    "Approval",
    "ApprovalEvent",
    "BrainEvent",
    "ChatCompletionStream",
    "Content",
    "DoneEvent",
    "DownloadedFile",
    "Event",
    "EventPage",
    "EventStream",
    "FilePage",
    "Khumly",
    "KhumlyError",
    "Me",
    "MessageEvent",
    "MessageResult",
    "Model",
    "QueuedMessage",
    "RunResult",
    "SSEDecoder",
    "SSEMessage",
    "Schedule",
    "Session",
    "SessionPage",
    "StatusEvent",
    "StoredEvent",
    "StreamEvent",
    "TextEvent",
    "Upload",
    "WorkspaceFile",
    "__version__",
    "assistant_text",
    "iter_sse",
]
