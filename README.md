# khumly (Python)

The official Python SDK for the **Khumly Agent API**: your Khumly AI agent inside any system: an ERP, a shop, a
chat bot, a cron job. The same agent as on khumly.com/ai, with the same tools, files, plugins and credits.

- Zero dependencies (the standard library only), Python 3.9+, typed (`py.typed`).
- Retries `429`/`503` with backoff (respecting `retry-after`), timeouts, typed errors, a strict SSE parser,
  auto-reconnecting session streams.
- Docs: [agent.khumly.com/docs](https://agent.khumly.com/docs) (API reference, examples).

## Install

Works today, from Khumly's own package index:

```sh
pip install khumly --extra-index-url https://agent.khumly.com/pypi/simple/
```

Coming to PyPI: `pip install khumly` (the same package; not on PyPI yet).

Or straight from this repository: `pip install git+https://github.com/khumly/khumly-python.git`.

## 1. Get a key

Open **my.khumly.com → "API and SDK"**, create a key and copy it (it is shown once). Keep it on your server:

```sh
export KHUMLY_API_KEY="khk_…"
```

A key acts as **your** agent and spends **your** credits. Never ship it in a web page, a desktop app or a phone app.

## 2. Ask your agent

```python
from khumly import Khumly

client = Khumly()  # reads KHUMLY_API_KEY

r = client.run("Please summarize sales for today")
print(r.output_text)
```

`run()` is one request, one answer. It returns a `RunResult(session_id, message_id, state, output_text, error)`.
Continue the conversation with `session_id`:

```python
first = client.run("Which customer bought the most this month?", title="Sales Q&A")
nxt = client.run("And who came second?", session_id=first.session_id)
```

## 3. Stream a turn

```python
from khumly import TextEvent, ApprovalEvent, DoneEvent

session = client.sessions.create(title="Daily report")
for ev in client.sessions.send_stream(session.id, "Write today's sales report"):
    if isinstance(ev, TextEvent):
        print(ev.text)
    elif isinstance(ev, ApprovalEvent):
        print("the agent asks:", ev.body)
    elif isinstance(ev, DoneEvent):
        print("finished:", ev.state)
```

The loop ends after `done`. Every event has `.type` (`event`, `status`, `text`, `approval`, `message`, `brain`,
`done`) and `.data` (the API's dict). An `error` event raises `KhumlyError`.

Follow everything in a session until you stop (it reconnects by itself from the last `seq`):

```python
with client.sessions.stream(session.id, after=last_seq) as events:
    for ev in events:
        ...
```

## 4. Sessions and messages

```python
page = client.sessions.list(limit=20)          # SessionPage(sessions, next)
s = client.sessions.create(title="ERP bot")

client.sessions.send(s.id, "Import the attached price list")            # queued, returns at once
r = client.sessions.send(s.id, "How many SKUs?", wait=True)            # MessageResult with output_text and events
events = client.sessions.events(s.id, after=0, limit=200)               # EventPage(events, revision)
client.sessions.stop(s.id)
client.sessions.update(s.id, archived=True)
client.sessions.delete(s.id)
```

`Event.text` gives the text of an `assistant/message` event.

## 5. Files and images

```python
img = client.files.upload("receipt.jpg")       # a path, bytes or a binary file object (≤ 20 MB)
r = client.run([{"type": "text", "text": "Read this receipt and add up the total"}, img.as_image()])

for f in client.files.list().files:
    print(f.path, f.size)
client.files.download("workspace/report.xlsx").save("report.xlsx")
```

## 6. Approvals and schedules

```python
for a in client.approvals.list():
    client.approvals.answer(a.approval_id, "allowed-once")   # or "rejected" / "cancelled"

job = client.schedules.create(name="Morning sales", prompt="Summarize sales for yesterday", kind="daily", time="08:00", tz="Asia/Singapore")
client.schedules.run(job.id)
client.schedules.update(job.id, paused=True)
client.schedules.delete(job.id)
```

## 7. OpenAI-compatible

```python
c = client.chat.completions.create(model="khumly-agent", messages=[{"role": "user", "content": "Hello"}])
print(c["choices"][0]["message"]["content"], c["khumly"]["session_id"])

stream = client.chat.completions.create(messages=[{"role": "user", "content": "Hello"}], stream=True)
for chunk in stream:
    print(chunk["choices"][0]["delta"].get("content", ""), end="")
# continue with session_id=stream.session_id
```

Or the official `openai` package:

```python
from openai import OpenAI

openai = OpenAI(api_key=os.environ["KHUMLY_API_KEY"], base_url="https://agent.khumly.com/v1", timeout=660)
c = openai.chat.completions.create(model="khumly-agent", messages=[{"role": "user", "content": "Hi"}])
```

## Errors

Every failure raises `KhumlyError` with `status` (HTTP, or 0 client-side), `code`, `message`, and when relevant
`retry_after`, `message_id`, `session_id`, `request_id`.

```python
from khumly import KhumlyError

try:
    client.run("A long report", timeout=600)
except KhumlyError as e:
    if e.code == "timeout":
        ...  # the message keeps running: follow it with client.sessions.stream / events
    else:
        raise
```

Codes: `unauthorized` 401, `forbidden` 403, `not_found` 404, `bad_request` 400, `conflict` 409, `rate_limited` 429,
`agent_unavailable` 503, `timeout` 504; client side (status 0): `network_error`, `request_timeout`,
`stream_interrupted`. 429 and 503 are retried up to 3 times (`max_retries=`); network errors only for reads.

## Options

```python
Khumly(
    api_key="khk_…",                         # default: env KHUMLY_API_KEY
    base_url="https://agent.khumly.com/v1",  # default (env KHUMLY_BASE_URL overrides)
    timeout=60.0,                            # one ordinary request; waiting calls get their wait + 30 s
    max_retries=3,
    headers={"x-my-trace": "…"},
)
```

`repr(client)` and errors never contain the key; `client.key_hint` shows `khk_<id>_…` for logs.

## Development

No dependencies to install. The tests run against an in-process mock of the API (no key, no network):

```sh
python -m unittest discover -s tests
```

## License

MIT
