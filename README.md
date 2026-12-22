# khumly: Python SDK for the Khumly Agent API

[![PyPI](https://img.shields.io/pypi/v/khumly.svg)](https://pypi.org/project/khumly/) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE) ![python: 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg) ![dependencies: 0](https://img.shields.io/badge/dependencies-0-brightgreen.svg)

**`khumly` is the official Python SDK for the Khumly Agent API, the REST API of Khumly's AI agent.** It lets any
Python program (an ERP job, a shop backend, a chat bot, a cron script) give a task to your own Khumly AI agent and get
the finished result back, with streaming, files and images, approvals, scheduled tasks, flows and the agent's own
tools.

Zero dependencies (standard library only) · Python 3.9+ · typed (`py.typed`) · MIT licence

[khumly.com/developers](https://khumly.com/developers) · [Python SDK docs](https://agent.khumly.com/docs/sdk/python) ·
[API reference](https://agent.khumly.com/docs/api) · [OpenAPI 3.1](https://agent.khumly.com/v1/openapi.json) ·
[TypeScript SDK](https://github.com/khumly/khumly-js) · [MCP connector](https://github.com/khumly/khumly-mcp) ·
[Examples](https://github.com/khumly/khumly-examples)

## Install

```sh
pip install khumly
```

> **Version note.** This repository is version 0.3.0; PyPI serves 0.1.0 today. Everything here works
> with 0.1.0 except the rows marked newer than 0.1.0 in the table below, which reach PyPI with the
> next release. To use this repository's version now: `pip install git+https://github.com/khumly/khumly-python.git`.

## Quickstart (30 seconds)

1. Create an API key at [my.khumly.com/developers](https://my.khumly.com/developers) ("API and SDK") and copy it: it
   is shown once.
2. Keep it in an environment variable on your server, and give your agent a task:

```sh
export KHUMLY_API_KEY="khk_..."
```

```python
from khumly import Khumly

client = Khumly()  # reads KHUMLY_API_KEY
print(client.run("Write three product names for a handmade candle shop").output_text)
```

`run()` is one request, one answer. To watch the answer arrive, send images or continue the conversation, see the
[guide](#guide).

## What you can do

| Capability | Call | Since |
|---|---|---|
| Give the agent a task and wait for the answer | `client.run(input, session_id=, model=, title=, timeout=)` | 0.1.0 |
| Stream a turn as it happens (server-sent events) | `client.sessions.send_stream(id, content)` | 0.1.0 |
| Follow a session from any client, reconnecting by itself | `client.sessions.stream(id, after=)` | 0.1.0 |
| Sessions: list, create, get, rename, archive, delete, stop | `client.sessions.*` | 0.1.0 |
| Send images and files (up to 20 MB), download what the agent made | `client.files.upload / list / download` | 0.1.0 |
| Answer the questions the agent asks before risky actions | `client.approvals.list / answer` | 0.1.0 |
| Scheduled tasks: once, daily or weekly | `client.schedules.list / create / update / delete / run` | 0.1.0 |
| The standard chat-completions format | `client.chat.completions.create(...)` | 0.1.0 |
| The account, the key's scopes and the models | `client.me()`, `client.models()` | 0.1.0 |
| Flows (no-code automations): build, run, follow runs, n8n import and export | `client.flows.*` | 0.2.0 |
| The assistant's own tools: Flows, Book Studio, Drama Studio, Audio Studio, Game Studio | `client.tools.list / get / call` | 0.2.0 |
| Search the plugin library; list the assistant's plugins | `client.plugins.search / mine` | 0.2.0 |
| Retries for `429`/`503` (honouring `retry-after`), timeouts, typed errors | built in | 0.1.0 |

Khumly opens each tool group to accounts step by step, so `client.tools.list()` lists only the groups open to yours
(the list may be empty).

## REST API, SDK, MCP connector or remote MCP URL: which one?

| You want to | Use | Where | Status today |
|---|---|---|---|
| Call your agent from any language, a low-code tool or `curl` | **REST API** (Agent API v1) | `https://agent.khumly.com/v1`, described by [OpenAPI 3.1](https://agent.khumly.com/v1/openapi.json) | Live; needs an API key |
| Call your agent from Python or TypeScript, with retries, streaming and types | **SDK** | [`khumly`](https://github.com/khumly/khumly-python) on PyPI, [`@khumly/agent`](https://github.com/khumly/khumly-js) on npm | Live; needs an API key |
| Let an AI app that supports remote MCP servers (Claude, ChatGPT, Cursor, VS Code, Claude Code) search Khumly | **Remote MCP URL** | `https://mcp.khumly.com/mcp` (Streamable HTTP) | Live for the public, read-only tools; no key |
| Connect an MCP client that only runs local (stdio) servers | **MCP connector** | [`@khumly/mcp`](https://github.com/khumly/khumly-mcp) | Ready in its repository; not on npm yet |
| Give an MCP client your own assistant's tools (Flows, the studios, plugin search) | Remote MCP URL or the connector, with an API key that has the `mcp` scope | as above | Being rolled out: until it reaches your account, the server answers with the public tools only |

The REST API also has endpoints the SDKs do not wrap yet, such as Book Studio (`/v1/books`) and Audio Studio
(`/v1/audio`): see the [API reference](https://agent.khumly.com/docs/api).

## Guide

### 1. Get a key

Open **my.khumly.com → "API and SDK"**, create a key and copy it (it is shown once). Keep it on your server:

```sh
export KHUMLY_API_KEY="khk_…"
```

A key acts as **your** agent and spends **your** credits. Never ship it in a web page, a desktop app or a phone app.

### 2. Ask your agent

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

### 3. Stream a turn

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

### 4. Sessions and messages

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

### 5. Files and images

```python
img = client.files.upload("receipt.jpg")       # a path, bytes or a binary file object (≤ 20 MB)
r = client.run([{"type": "text", "text": "Read this receipt and add up the total"}, img.as_image()])

for f in client.files.list().files:
    print(f.path, f.size)
client.files.download("workspace/report.xlsx").save("report.xlsx")
```

### 6. Approvals and schedules

```python
for a in client.approvals.list():
    client.approvals.answer(a.approval_id, "allowed-once")   # or "rejected" / "cancelled"

job = client.schedules.create(name="Morning sales", prompt="Summarize sales for yesterday", kind="daily", time="08:00", tz="Asia/Singapore")
client.schedules.run(job.id)
client.schedules.update(job.id, paused=True)
client.schedules.delete(job.id)
```

### 7. The chat-completions format

```python
c = client.chat.completions.create(model="khumly-agent", messages=[{"role": "user", "content": "Hello"}])
print(c["choices"][0]["message"]["content"], c["khumly"]["session_id"])

stream = client.chat.completions.create(messages=[{"role": "user", "content": "Hello"}], stream=True)
for chunk in stream:
    print(chunk["choices"][0]["delta"].get("content", ""), end="")
# continue with session_id=stream.session_id
```

Other chat-completions client libraries work the same way: base URL `https://agent.khumly.com/v1`, your Khumly key as
the API key, model `khumly-agent`, and a long timeout (10 minutes or more), because the agent runs its full loop
(tools, files, plugins) before it answers. Examples: [agent.khumly.com/docs/examples/chat-completions](https://agent.khumly.com/docs/examples/chat-completions).

### 8. The assistant's tools and plugins (0.2.0)

Call your assistant's own tools directly, without a chat turn: Flows, Book Studio, Drama Studio (`series`), Audio
Studio, Game Studio and the plugin library. A tool shows in `tools.list()` once Khumly has opened its group, the group
is on for your account, and the key has one of its scopes: `<group>:read` for the read-only tools, `<group>:write` for
the rest (`books:read`, `books:write`, `series:read`, `audio:write`, `games:read`, `plugins:read`, …; write brings read,
and the older `flows` scope counts as `flows:read` + `flows:write`). Pick the scopes when you create the key.

```python
for t in client.tools.list():
    print(t.name, t.scope, t.credits)          # credits: free | metered | estimate_first

tool = client.tools.get("book_status")         # tool.input_schema, tool.group, tool.read_only
r = client.tools.call("book_status", {"book_id": "b_123"})
if r.is_error:
    print("the tool said:", r.result)          # a refusal, e.g. a price to accept first
else:
    print(r.result)
```

A call runs as the key's owner with the same checks and credits as in the app. A tool's own refusal is an answer
(`is_error` True, `result` is its message), not an exception. A key with a group's read scope but not its write one
raises `KhumlyError` `forbidden` (403) with `e.required_scope` (for example `books:write`). Each key has a tool budget
a minute (a read counts 1, a change 3, a paid start 10); a `429` is retried for you after `retry-after`.

The plugin library (`plugins:read`):

```python
found = client.plugins.search("make a PDF invoice", free=True, limit=5)   # from_="khumly" | "market" | "world" or a list
if not found.is_error:
    for p in found.result.items:                                         # PluginHit(ref, title, what, offer, …)
        print(p.ref, p.title, p.offer)

mine = client.plugins.mine()
if not mine.is_error:
    print([p.ref for p in mine.result.plugins if p.on])
```

### 9. Omnichannel

`client.omnichannel` turns one brief into posts for many channels (TikTok, Instagram, Facebook, YouTube, X, Threads,
LinkedIn, Discord, Slack, Telegram, custom connectors). It also covers jobs you can pause, rewind and reset, items
with versions and duplicate checks, analytics, intel from the sources you give, and ad plans.

It is behind the owner's switch and **off by default**: until it is on for your account, every call raises
`KhumlyError` `not_found` (404) except `on()`. Nothing is posted or spent without the owner's confirmation. The bridge
stops before anything is scheduled. A paid post first answers `needs_confirmation` with its credits. An ad plan is only
a draft: Khumly never launches it or spends on it. Your approval just marks it ready for you to launch in your own ad
account.

```python
if client.omnichannel.on():
    job = client.omnichannel.run_bridge(channels=["tiktok", "discord"], topic="Our new menu", count_per_channel=2)
    drafts = client.omnichannel.items.list(status="draft")["items"]   # review, then items.approve / items.publish
```

### 10. Content studio

`client.content` runs the content studio (SEO, AEO, GEO, ASO). It covers the article bridge and its jobs, posts made
of blocks with versions, meta and JSON-LD, the 4-pillar audit, publish and export.

It is behind the owner's switch and **off by default** (every call but `on()` raises `not_found` until it is on).
Nothing is published or spent without the owner's confirmation. The hero image first answers its price
(`needs_accept`) and is made only when you pass that price back as `accept_credits`.

```python
job = client.content.run_bridge("How soi shops use AI", locales=["en"], pause_at_stages=["audit"])
status = client.content.jobs.get(job["job_id"])        # its stage and every checkpoint
# once it has stopped at the audit:
markdown = client.content.export(job["post_id"], "md")
```

Answers are plain dicts, as the API gives them (see the API reference). The key needs the `chat` scope for both.

### 11. Khumly Publish (sell from outside)

`client.publish` lists digital files and APIs in **your own storefront** from a CI job or a script: create a draft,
upload files (up to 100 MB each), add a version, set plans and list it. The key needs the `publish:write` scope
(`publish:read` to read only). Plugins and games are built and published from the Khumly assistant's chat.

Listing needs the seller policy accepted (a `428 policy_required` answer names the current version). A paid listing
is reviewed first, the level-1 scan decides whether a version is released now, and payout accounts and money stay in
Khumly. Every call raises `not_found` until Khumly opens Publish to the account.

```python
item = client.publish.items.create("digital", "Line icon pack")
f = client.publish.upload_file("dist/icons.zip")
client.publish.items.add_version(item["id"], "1.0.0", [{**f, "name": "icons.zip"}], release=True)
client.publish.items.set_plans(item["id"], [{"model": "one_time", "price": 4, "currency": "USD"}])
client.publish.items.publish(item["id"], policy_version="<the current version>")
```

### Errors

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

Codes: `unauthorized` 401, `forbidden` 403, `not_found` 404, `bad_request` 400, `conflict` 409, `too_large` 413, `rate_limited` 429,
`agent_unavailable` 503, `timeout` 504; client side (status 0): `network_error`, `request_timeout`,
`stream_interrupted`. 429 and 503 are retried up to 3 times (`max_retries=`); network errors only for reads.

### Options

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

## FAQ

### What is Khumly?

Khumly is an AI platform where people get real work done with their own AI agent, Khumly Agent, and sell and earn on
the Khumly marketplace. Developers connect to it in three ways: the Agent API (REST), the official SDKs for Python and
TypeScript, and Khumly's Model Context Protocol (MCP) server. Khumly is built by a Southeast Asian team, open first in
Singapore and Malaysia.

### How is the Khumly Agent API different from a model API?

A model API returns text. The Agent API runs your whole Khumly agent for every message: it can read the images you
send, use its tools and plugins, write files to its workspace, and ask for approval before risky actions. You send the
task; the agent does the work and gives you the result. It is the same agent, with the same sessions, files and
credits, as on [khumly.com/ai](https://khumly.com/ai).

### Is it free?

Yes, to start. The SDKs, the MCP connector and the examples are free and open source (MIT). The public tools of
Khumly's MCP server need no account and no key. New Khumly accounts get starter credits, so you can try the Agent API
without paying; after that, your agent's work is paid with credits.

### What does it cost?

The API itself costs nothing extra in v1. What your agent does is charged to your Khumly credits, exactly as on
khumly.com/ai. After the starter credits, pay as you go with top-up credits that never expire, or choose a monthly or
yearly plan. Each of the assistant's tools says how it is paid: `free` (never uses credits), `metered` (steps that use
AI or media spend credits as they run) or `estimate_first` (you get the price first, and paid work starts only with
the price you accepted). Current prices, in your currency: [khumly.com/pricing](https://khumly.com/pricing). How
pay-as-you-go credits work for the API:
[agent.khumly.com/docs/guides/pay-as-you-go-agent-api](https://agent.khumly.com/docs/guides/pay-as-you-go-agent-api).

### Do I need an API key, and where do I get one?

For the Agent API and the SDKs, yes. Open [my.khumly.com/developers](https://my.khumly.com/developers) ("API and
SDK"), create a key, choose its scopes and copy it: it is shown once. The public MCP tools need no key. A key acts as
**you** and spends **your** credits: keep it on a server (never in a web page, a phone app or a repository), give it
only the scopes it needs, and revoke it there if it leaks. A revoked key stops working within a minute.

### Which Python versions and platforms does it support?

Python 3.9 or newer, on any operating system. It uses only the standard library, so it also runs where you cannot
install packages with native code. It is typed (`py.typed`) for mypy and pyright.

### Does it work with tools built for the chat-completions format?

Yes. `POST /v1/chat/completions` speaks the standard chat-completions format, so client libraries and tools built for
it work with three changes: base URL `https://agent.khumly.com/v1`, your Khumly key, and model `khumly-agent`. Give
the client a long timeout (10 minutes or more): the agent runs its full loop before it answers.

### Is there an OpenAPI spec for the Khumly Agent API?

Yes: OpenAPI 3.1 at [agent.khumly.com/v1/openapi.json](https://agent.khumly.com/v1/openapi.json). Use it with code
generators, API clients and AI tools that read OpenAPI. The human-readable reference is at
[agent.khumly.com/docs/api](https://agent.khumly.com/docs/api).

### How do I connect Claude Desktop to Khumly?

Add Khumly as a custom connector: **Settings → Connectors → Add custom connector**, name it `Khumly` and paste
`https://mcp.khumly.com/mcp`. No key is needed for the public tools. If you prefer a local (stdio) server in
`claude_desktop_config.json`, use the MCP connector [`@khumly/mcp`](https://github.com/khumly/khumly-mcp)
(ready in its repository, not on npm yet). Then ask, for example: *"Find a lo-fi beat pack on Khumly and give me the link."*

### What are the rate limits?

Requests a minute per key follow your plan: 60 on the free plan, 120 to 3,000 on paid plans. A free account's key
also has 5,000 requests a Bangkok day (paid plans: no daily cap), and 5 open streams per user (10 to 100 on paid
plans). Library search results are capped at 2,000 a day on the free plan and 20,000 on paid plans. Calls of the assistant's tools also count
against a per-key budget (by default 60 a minute: a read counts 1, a change 3, a paid start 10). Over a limit the API
answers `429` with `Retry-After`; the SDKs wait and retry for you.

### Is Khumly open source?

The client code is: the SDKs, the MCP connector and the examples are MIT-licensed. The Khumly service, the Agent API,
the MCP server, the plugin library index, the models and the brand are not open source; you use them under
[Khumly's terms](https://khumly.com/terms). See [NOTICE.md](NOTICE.md) and [TRADEMARKS.md](TRADEMARKS.md).

## Development

No dependencies to install. The tests run against an in-process mock of the API (no key, no network):

```sh
python -m unittest discover -s tests
```

## Links

- Khumly for developers: [khumly.com/developers](https://khumly.com/developers)
- Docs: [agent.khumly.com/docs](https://agent.khumly.com/docs) · API reference:
  [agent.khumly.com/docs/api](https://agent.khumly.com/docs/api)
- OpenAPI 3.1: [agent.khumly.com/v1/openapi.json](https://agent.khumly.com/v1/openapi.json)
- MCP server: `https://mcp.khumly.com/mcp` · Server Card:
  [mcp.khumly.com/mcp/server-card](https://mcp.khumly.com/mcp/server-card)
- API keys: [my.khumly.com/developers](https://my.khumly.com/developers) · Pricing:
  [khumly.com/pricing](https://khumly.com/pricing) · Help: [khumly.com/help](https://khumly.com/help)
- Repositories: [khumly-python](https://github.com/khumly/khumly-python) ·
  [khumly-js](https://github.com/khumly/khumly-js) · [khumly-mcp](https://github.com/khumly/khumly-mcp) ·
  [khumly-examples](https://github.com/khumly/khumly-examples)
- For language models: [llms.txt](llms.txt) (this repository) and
  [agent.khumly.com/llms.txt](https://agent.khumly.com/llms.txt)

## License, trademarks and security

The code in this repository is open source under the [MIT licence](LICENSE). The Khumly service, the Agent API, the
MCP server, the plugin library index, the models and the brand are not: see [NOTICE.md](NOTICE.md) and
[TRADEMARKS.md](TRADEMARKS.md). Found a security problem? Please report it privately: [SECURITY.md](SECURITY.md).

Khumly is built by a Southeast Asian team, open first in Singapore and Malaysia.

## Other languages

### ภาษาไทย

`khumly` คือ SDK ภาษา Python อย่างเป็นทางการของ Khumly Agent API ใช้สั่งงาน AI agent ของคุณบน Khumly จากระบบอื่น (ERP, ร้านค้าออนไลน์, แชทบอท, สคริปต์) แล้วรับผลลัพธ์กลับมา โดยไม่ต้องติดตั้งไลบรารีอื่นเพิ่ม

- ติดตั้ง: `pip install khumly` แล้วสร้างคีย์ที่ [my.khumly.com/developers](https://my.khumly.com/developers) เก็บไว้ในตัวแปร `KHUMLY_API_KEY` บนเซิร์ฟเวอร์เท่านั้น
- เริ่มใช้ฟรีด้วยเครดิตเริ่มต้น ค่าใช้งานหักจากเครดิตของบัญชีเหมือนใช้บน khumly.com/ai คู่มือภาษาไทย: [agent.khumly.com/docs/th/sdk/python](https://agent.khumly.com/docs/th/sdk/python)

### Bahasa Melayu

`khumly` ialah SDK Python rasmi untuk Khumly Agent API: beri tugasan kepada ejen AI Khumly anda daripada sistem lain (ERP, kedai dalam talian, bot sembang, skrip) dan terima hasilnya, tanpa kebergantungan lain.

- Pasang dengan `pip install khumly`, kemudian cipta kunci API di [my.khumly.com/developers](https://my.khumly.com/developers) dan simpan dalam `KHUMLY_API_KEY` pada pelayan anda sahaja.
- Mula secara percuma dengan kredit permulaan; penggunaan ditolak daripada kredit akaun anda. Dokumentasi: [agent.khumly.com/docs](https://agent.khumly.com/docs)

### Bahasa Indonesia

`khumly` adalah SDK Python resmi untuk Khumly Agent API: berikan tugas kepada agen AI Khumly Anda dari sistem lain (ERP, toko online, chatbot, skrip) dan terima hasilnya, tanpa dependensi tambahan.

- Instal dengan `pip install khumly`, lalu buat kunci API di [my.khumly.com/developers](https://my.khumly.com/developers) dan simpan di `KHUMLY_API_KEY` hanya di server Anda.
- Mulai gratis dengan kredit awal; pemakaian dipotong dari kredit akun Anda. Dokumentasi: [agent.khumly.com/docs](https://agent.khumly.com/docs)

### Tiếng Việt

`khumly` là SDK Python chính thức cho Khumly Agent API: giao việc cho AI agent Khumly của bạn từ hệ thống khác (ERP, cửa hàng trực tuyến, chatbot, script) và nhận lại kết quả, không cần thư viện phụ thuộc nào khác.

- Cài đặt: `pip install khumly`, rồi tạo khóa API tại [my.khumly.com/developers](https://my.khumly.com/developers) và chỉ lưu nó trong biến `KHUMLY_API_KEY` trên máy chủ của bạn.
- Bắt đầu miễn phí với tín dụng khởi đầu; chi phí sử dụng được trừ vào tín dụng của tài khoản. Tài liệu: [agent.khumly.com/docs](https://agent.khumly.com/docs)

### 简体中文

`khumly` 是 Khumly Agent API 的官方 Python SDK：从其他系统（ERP、网店、聊天机器人、脚本）把任务交给你自己的 Khumly AI 智能体并取回结果，无需任何第三方依赖。

- 安装：`pip install khumly`，然后在 [my.khumly.com/developers](https://my.khumly.com/developers) 创建 API 密钥，只保存在服务器的 `KHUMLY_API_KEY` 环境变量中。
- 可免费开始使用（新账户有初始积分），用量从账户积分中扣除。文档：[agent.khumly.com/docs](https://agent.khumly.com/docs)
