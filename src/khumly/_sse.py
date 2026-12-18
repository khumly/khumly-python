"""A server-sent events parser that follows the WHATWG rules.

Lines end in CRLF, LF or CR (also when a CRLF is split across two reads), ``:`` lines are comments (the API's
``: ping``), several ``data:`` lines join with "\\n", one space after the colon is dropped, an event dispatches on a
blank line. Bytes are decoded as incremental UTF-8, so a multi-byte character cut in half by the network is put back together.
"""

from __future__ import annotations

import codecs
from dataclasses import dataclass
from typing import Iterable, Iterator, List, Optional


@dataclass
class SSEMessage:
    event: str
    data: str
    id: Optional[str] = None
    retry: Optional[int] = None


class SSEDecoder:
    def __init__(self) -> None:
        self._buf = ""
        self._skip_lf = False
        self._started = False
        self._event = ""
        self._data: List[str] = []
        self._last_id: Optional[str] = None
        self._retry: Optional[int] = None

    def push(self, text: str) -> List[SSEMessage]:
        out: List[SSEMessage] = []
        s = text
        if not self._started and s:
            self._started = True
            if s[0] == "﻿":
                s = s[1:]
        if self._skip_lf and s:
            self._skip_lf = False
            if s[0] == "\n":
                s = s[1:]
        b = self._buf + s
        start = 0
        i = 0
        n = len(b)
        while i < n:
            c = b[i]
            if c == "\n" or c == "\r":
                self._line(b[start:i], out)
                if c == "\r":
                    if i + 1 < n:
                        if b[i + 1] == "\n":
                            i += 1
                    else:
                        self._skip_lf = True
                start = i + 1
            i += 1
        self._buf = b[start:]
        return out

    def end(self) -> List[SSEMessage]:
        out: List[SSEMessage] = []
        if self._buf:
            self._line(self._buf, out)
        self._buf = ""
        self._dispatch(out)
        return out

    def _line(self, line: str, out: List[SSEMessage]) -> None:
        if line == "":
            self._dispatch(out)
            return
        if line[0] == ":":
            return
        field, sep, value = line.partition(":")
        if sep and value.startswith(" "):
            value = value[1:]
        if field == "event":
            self._event = value
        elif field == "data":
            self._data.append(value)
        elif field == "id":
            if "\x00" not in value:
                self._last_id = value
        elif field == "retry":
            if value.isdigit():
                self._retry = int(value)

    def _dispatch(self, out: List[SSEMessage]) -> None:
        if self._data:
            out.append(SSEMessage(self._event or "message", "\n".join(self._data), self._last_id, self._retry))
        self._event = ""
        self._data = []
        self._retry = None


def iter_sse(chunks: Iterable[bytes]) -> Iterator[SSEMessage]:
    """The events of a byte stream (any chunking)."""
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    sse = SSEDecoder()
    for chunk in chunks:
        if chunk:
            yield from sse.push(decoder.decode(chunk))
    yield from sse.push(decoder.decode(b"", final=True))
    yield from sse.end()
