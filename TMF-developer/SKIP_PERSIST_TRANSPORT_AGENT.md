# Skip DB Persistence for Transport Agent (/ita) Stream Messages

## Background

The TMF stack proxies A2A (Agent-to-Agent) SSE streams through two services:

```
Fabric  →  adapter-gcp  →  agent_proxy  →  downstream agent
```

`agent_proxy` writes every SSE frame to PostgreSQL (`historical_conversations`, `execution_history`, `execution_approvals`). For the **transport/ITA agent** (`/ita` routes) this persistence is not needed and adds unnecessary DB load.

---

## Solution: `X-Skip-Persist` Header

A custom HTTP header propagates the "skip DB writes" signal from adapter-gcp to agent_proxy without changing any shared interfaces or adding a new endpoint.

### Flow

```
/ita/* route in adapter-gcp
        │  adds header  X-Skip-Persist: true
        ▼
agent_proxy  /a2a/{kid}/message:stream
        │  checks header, skips all 4 DB write points
        ▼
(stream passes through to caller unchanged)
```

---

## Changes Made

### 1. `adapter-gcp/app/routes/fabric.py`

**`_dispatch_send` and `_dispatch_stream`** — added `skip_persist: bool = False` keyword argument. When `True`, `X-Skip-Persist: true` is injected into the forwarded headers before the request is sent to agent_proxy.

```python
# _dispatch_send
async def _dispatch_send(..., *, check_scope: bool = True, skip_persist: bool = False):
    ...
    if skip_persist:
        fwd_headers["X-Skip-Persist"] = "true"

# _dispatch_stream
async def _dispatch_stream(..., *, check_scope: bool = True, skip_persist: bool = False):
    ...
    if skip_persist:
        fwd_headers["X-Skip-Persist"] = "true"
```

**All 4 `/ita` route handlers** — pass `skip_persist=True` to their dispatch call:

| Route | Handler |
|---|---|
| `POST /ita/a2a/{agent_key}/message:send` | `ita_message_send` |
| `POST /ita/a2a/{agent_key}/message:stream` | `ita_message_stream` |
| `POST /ita/message:send` | `ita_message_send_bare` |
| `POST /ita/message:stream` | `ita_message_stream_bare` |

Non-`/ita` routes (`/a2a/*`, bare `/message:*`) are **not affected** — they continue to persist normally.

---

### 2. `agent_proxy/main.py`

In the `message_stream` endpoint, `skip_persist` is read from the incoming header once before `gen()` is defined, then captured in the closure:

```python
skip_persist = request.headers.get("X-Skip-Persist", "").lower() == "true"
if skip_persist:
    logger.info("X-Skip-Persist=true for /a2a/%s/message:stream — DB writes suppressed", agent_key)
```

The four DB write points inside `gen()` are each guarded:

| Guard | DB operation | Table |
|---|---|---|
| `if not skip_persist:` | `_persist_execution_history(...)` | `execution_history` |
| `if source_pattern == "stream" and not skip_persist:` | `_persist_conversation(...)` Pattern B | `historical_conversations` |
| `if meta.get("status") == "awaiting_approval" and not skip_persist:` | `db_upsert_execution_approval(...)` | `execution_approvals` |
| `if source_pattern == "send" and last_frame is not None and not skip_persist:` | `_persist_conversation(...)` Pattern A | `historical_conversations` |

The SSE stream itself is **not altered** — frames are still yielded to the caller in full. Only the side-effect DB writes are skipped.

---

## Deployment

Both services need to be rebuilt and redeployed after this change:

```bash
# adapter-gcp
docker build -t adapter-gcp:latest .
kubectl rollout restart deployment/adapter-gcp

# agent_proxy
docker build -t agent-proxy:latest .
kubectl rollout restart deployment/agent-proxy
```

---

## Verification

In agent_proxy logs, a transport agent request will show:

```
X-Skip-Persist=true for /a2a/<kid>/message:stream — DB writes suppressed
```

And **no** new rows will appear in `historical_conversations`, `execution_history`, or `execution_approvals` for that request.

Regular (non-ITA) agent calls will continue to write to the DB as before.
