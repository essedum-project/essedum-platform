# API Reference — Server / Adapter / Agent

Wire format of every endpoint each component exposes, plus the outbound calls each component makes downstream. URLs in this doc reflect the **proxy_flow** (Catalyst certs + local stub) variant; other variants differ only in hostnames and TLS flavour (see the per-folder README for those).

## Quick endpoint map

| Component | Endpoint | Method | Transport | Direction |
|---|---|---|---|---|
| Server | `/agents` | POST | HTTPS + mTLS | inbound (from Adapter) |
| Server | `/a2a/{kid}/message:send` | POST | HTTPS + mTLS | inbound (from external orchestrator / Postman) |
| Adapter (south) | `/agents` | POST | HTTP | inbound (from Agent) |
| Adapter (north) | `/a2a/{kid}/message:send` | POST | HTTPS + mTLS | inbound (from Server) |
| Agent | `/register` | POST | HTTP | inbound (manual trigger) |
| Agent | `/a2a` | POST | HTTP | inbound (from Adapter) |

Plus three outbound calls each component makes:

| Caller | Target | Endpoint hit |
|---|---|---|
| Agent | Adapter (south) | `POST http://localhost:8500/agents` |
| Adapter (south) | Server | `POST https://localhost:8000/agents` (mTLS) |
| Adapter (north) | Agent | `POST http://localhost:9001/a2a` |
| Server | Adapter (north) | `POST https://localhost:8501/a2a/{kid}/message:send` (mTLS) |

---

## 1. Agent

### 1.1 POST /register

The "kick off registration" trigger. No body — the Agent owns its own identity.

#### Request

```
POST http://localhost:9001/register
```

| Header | Value |
|---|---|
| (none required) | |

```http
(empty body)
```

#### Response

```http
HTTP/1.1 200 OK
Content-Type: application/json

{
  "kid": "demo-provider--demo-agent-44091b63"
}
```

Error case (Adapter unreachable):

```http
HTTP/1.1 502 Bad Gateway
Content-Type: application/json

{ "error": "adapter unreachable: <exception details>" }
```

#### What the Agent does internally

1. Builds its Agent Card (see §1.2 outbound below).
2. POSTs to the Adapter at `http://localhost:8500/agents`.
3. Parses the kid from the Adapter's response, saves it to `MY_KID`.
4. Returns the kid to the caller.

→ Implemented in [agent.py](agent.py) `AgentHandler.do_POST` `/register` branch + `register_with_adapter()`.

---

### 1.2 POST /a2a

The endpoint that **receives a delegated task** from the Adapter and responds with an **SSE event stream** of progress + completion.

#### Request

```
POST http://localhost:9001/a2a
```

| Header | Value |
|---|---|
| `Content-Type` | `application/json` |
| `X-Sender-Kid` | (forwarded by Adapter, informational) |

Body — JSON-RPC envelope:

```json
{
  "jsonrpc": "2.0",
  "id": "rpc-1",
  "method": "message/send",
  "params": {
    "message": {
      "messageId": "msg-1",
      "role": "ROLE_USER",
      "parts": [
        {
          "text": "Diagnose fault on cell site DUB-RAN-042",
          "media_type": "text/plain",
          "metadata": {
            "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
              "taskDescription": "Diagnose fault on cell site DUB-RAN-042",
              "targetType": "TELECOM_TASK_TYPE_FAULT_MANAGEMENT",
              "constraints": { "priority": "TASK_PRIORITY_HIGH" }
            }
          }
        }
      ],
      "extensions": ["https://github.com/a2a-t/extensions-telecom/task-t/nl/v1"]
    }
  }
}
```

A part can alternatively be `data` (JSON), `raw` (base64-encoded bytes), or `url` — see [REGISTRATION_AND_DELEGATION.md](REGISTRATION_AND_DELEGATION.md) for the variants.

#### Response

```http
HTTP/1.1 200 OK
Content-Type: text/event-stream
Cache-Control: no-cache
Connection: keep-alive
```

Body is an SSE stream of four **`TaskStatusUpdateEvent`** frames ([a2a.proto:296](../A2A-T/specification/a2a.proto#L296)) emitted across ~3 seconds. Every frame uses `event: status-update`; the state progression inside the payload tells you which phase you're in:

```
event: status-update
data: {"task_id":"task-abc12345","context_id":"ctx-xyz98765","status":{"state":"TASK_STATE_SUBMITTED","timestamp":"2026-05-14T10:15:30Z","message":{"message_id":"...","role":"ROLE_AGENT","task_id":"task-abc12345","context_id":"ctx-xyz98765","parts":[{"text":"Task acknowledged"}]}},"metadata":{"in_reply_to":"msg-1"}}

event: status-update
data: {"task_id":"task-abc12345","context_id":"ctx-xyz98765","status":{"state":"TASK_STATE_WORKING","timestamp":"2026-05-14T10:15:31Z","message":{"message_id":"...","role":"ROLE_AGENT","task_id":"task-abc12345","context_id":"ctx-xyz98765","parts":[{"text":"Update 1: collecting alarms from RAN OSS"}]}}}

event: status-update
data: {"task_id":"task-abc12345","context_id":"ctx-xyz98765","status":{"state":"TASK_STATE_WORKING","timestamp":"2026-05-14T10:15:32Z","message":{"message_id":"...","role":"ROLE_AGENT","task_id":"task-abc12345","context_id":"ctx-xyz98765","parts":[{"text":"Update 2: correlating alarms with CM and PM data"}]}}}

event: status-update
data: {"task_id":"task-abc12345","context_id":"ctx-xyz98765","status":{"state":"TASK_STATE_COMPLETED","timestamp":"2026-05-14T10:15:33Z","message":{"message_id":"...","role":"ROLE_AGENT","task_id":"task-abc12345","context_id":"ctx-xyz98765","parts":[{"text":"Root cause: hardware fault on DUB-RAN-042 (RF unit)"}]}},"metadata":{"evidence":{"summary":"received 1 part(s): 1 text, 0 data, 0 raw, 0 url","text_parts":["Diagnose fault on cell site DUB-RAN-042"],"data_parts":[],"raw_parts":[],"url_parts":[]}}}
```

| `status.state` value | Meaning |
|---|---|
| `TASK_STATE_SUBMITTED` | request received, work hasn't started yet |
| `TASK_STATE_WORKING` | progress checkpoint (can fire any number of times) |
| `TASK_STATE_COMPLETED` | task succeeded — terminal, stream closes |
| `TASK_STATE_FAILED` / `CANCELED` / `REJECTED` | task ended otherwise — also terminal |
| `TASK_STATE_INPUT_REQUIRED` / `AUTH_REQUIRED` | task paused awaiting further input |

Terminal-ness is **inherent in the state** — no separate `final` boolean. Once the consumer sees a terminal state it stops reading.

Optional fields:

| Field | Where | Meaning |
|---|---|---|
| `metadata.in_reply_to` | on the SUBMITTED frame | the caller's original `messageId` for correlation (custom, demo-only) |
| `metadata.evidence` | on the COMPLETED frame | echo of what the Agent received (summary + per-type lists). Lives in `TaskStatusUpdateEvent.metadata` per the proto's allowance for arbitrary per-event metadata. |

→ Implemented in [agent.py](agent.py) `AgentHandler.do_POST` `/a2a` branch.

---

### 1.3 Outbound: Agent → Adapter

Triggered by `/register`:

```
POST http://localhost:8500/agents
Content-Type: application/json
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1
```

Body:

```json
{
  "agent_card": {
    "name": "Demo Agent",
    "description": "Worker agent (proxy flow, streaming); reaches Server via Adapter",
    "version": "1.0.0",
    "provider": { "organization": "Demo-Provider" },
    "skills": [{
      "id": "fault-diagnosis",
      "name": "Fault Diagnosis",
      "tags": ["fault", "RAN"]
    }],
    "supportedInterfaces": [{
      "url": "http://localhost:9001",
      "protocolBinding": "HTTP+JSON",
      "protocolVersion": "1.0"
    }]
  },
  "fabric_profile": {
    "agentKind": "AGENT_KIND_UTILITY_BASED",
    "functionalScenario": "FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT",
    "deployment": {
      "domain": "NETWORK_DOMAIN_RAN",
      "layer": "NETWORK_LAYER_NETWORK",
      "region": "Dublin",
      "url": "http://localhost:9001"
    }
  }
}
```

Note the card has **no `signatures`** field yet — the Adapter adds the JWS before forwarding.

Expected response: `200 OK` with `{"kid": "...", "agent_id": "..."}`.

---

## 2. Adapter

### 2.1 SOUTH: POST /agents (port 8500, plain HTTP)

The Agent calls here to register itself.

#### Request

```
POST http://localhost:8500/agents
Content-Type: application/json
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1
```

Body: identical to §1.3 above.

#### Response

```http
HTTP/1.1 200 OK
Content-Type: application/json

{
  "kid": "demo-provider--demo-agent-44091b63",
  "agent_id": "demo-provider--demo-agent-44091b63"
}
```

Error case (Server rejected JWS or unreachable):

```http
HTTP/1.1 502 Bad Gateway
Content-Type: application/json

{ "error": "server unreachable: <exception>" }
```

#### What the Adapter does internally

1. Reads `agent_url` from `agent_card.supportedInterfaces[0].url` and stores it.
2. **Rewrites** `supportedInterfaces[0].url` and `fabric_profile.deployment.url` to `https://localhost:8501` (its own north listener).
3. **JWS-signs** the rewritten card with the Infosys cert + intermediate; appends `signatures[]`.
4. POSTs the signed body to the Server at `https://localhost:8000/agents` over mTLS.
5. On success, stores `kid → agent_url` in its `_routes` table.
6. Returns the Server's response to the Agent unchanged.

→ Implemented in [adapter.py](adapter.py) `AdapterHandler.do_POST` `/agents` branch.

---

### 2.2 NORTH: POST /a2a/{kid}/message:send (port 8501, HTTPS + mTLS)

The Server calls here to forward a delegated task.

#### Request

```
POST https://localhost:8501/a2a/demo-provider--demo-agent-44091b63/message:send
Content-Type: application/json
X-Sender-Kid: server-orchestrator
(client cert presented via mTLS)
```

Body: same JSON-RPC envelope as §1.2 (passed through from the original caller).

#### Response

```http
HTTP/1.1 200 OK
Content-Type: text/event-stream
Cache-Control: no-cache
Connection: keep-alive
```

Body: relayed verbatim from the Agent's `/a2a` SSE stream (§1.2 response).

Error cases:

```http
HTTP/1.1 404 Not Found    → { "error": "unknown kid <kid>" }
HTTP/1.1 502 Bad Gateway  → { "error": "agent unreachable: <exception>" }
HTTP/1.1 404 Not Found    → { "error": "/a2a is only served on the north mTLS listener" }
```

#### What the Adapter does internally

1. Validates the inbound client cert via mTLS (Server's cert).
2. Extracts `kid` from the URL path; looks up `_routes[kid] → agent_url`.
3. Opens a streaming POST to `http://localhost:9001/a2a` with the same body.
4. Pipes SSE bytes from the Agent back to the Server line by line.

→ Implemented in [adapter.py](adapter.py) `AdapterHandler.do_POST` `/a2a/.../message:send` branch.

---

### 2.3 Outbound: Adapter → Server (mTLS)

Triggered by §2.1:

```
POST https://localhost:8000/agents
Content-Type: application/json
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1
(Infosys client cert presented via mTLS)
```

Body: same as §1.3 inbound **but with `agent_card.signatures[]` added**:

```json
{
  "agent_card": {
    "name": "Demo Agent",
    "provider": { "organization": "Demo-Provider" },
    "supportedInterfaces": [{
      "url": "https://localhost:8501",            // ← swapped from http://localhost:9001
      "protocolBinding": "HTTP+JSON",
      "protocolVersion": "1.0"
    }],
    "...other fields unchanged...": "...",
    "signatures": [
      {
        "protected": "eyJhbGciOiJSUzI1NiIsImtpZCI6Imluf...",
        "signature": "rqLPe5Wnu7yU3O8eyZ_dQ3iC2N9JG_8..."
      }
    ]
  },
  "fabric_profile": {
    "deployment": {
      "url": "https://localhost:8501"            // ← also swapped
    },
    "...other fields unchanged...": "..."
  }
}
```

Expected response: same as §2.1 — `200 OK` with kid or `400 signature_invalid`.

---

### 2.4 Outbound: Adapter → Agent (plain HTTP)

Triggered by §2.2:

```
POST http://localhost:9001/a2a
Content-Type: application/json
X-Sender-Kid: server-orchestrator
```

Body: pass-through of the JSON-RPC envelope received from Server.

Expected response: `200 OK` with `Content-Type: text/event-stream` and the SSE event stream from §1.2.

---

## 3. Server

### 3.1 POST /agents (port 8000, HTTPS + mTLS)

The Adapter calls here to register an agent. Inbound mTLS requires the caller to present a Catalyst-signed client cert.

#### Request

```
POST https://localhost:8000/agents
Content-Type: application/json
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1
(Infosys client cert presented via mTLS)
```

Body: identical to §2.3 above (with `signatures[]`).

#### Response — success

```http
HTTP/1.1 200 OK
Content-Type: application/json

{
  "kid": "demo-provider--demo-agent-44091b63",
  "agent_id": "demo-provider--demo-agent-44091b63"
}
```

The `kid` follows `<org-slug>--<name-slug>-<8hex>` per A2A-T spec.

#### Response — JWS validation failed

```http
HTTP/1.1 400 Bad Request
Content-Type: application/json

{
  "detail": "signature_invalid",
  "reason": "no signatures present"   ← or any of these reasons:
}
```

Possible `reason` values returned by [jws.py](jws.py) `verify_signed_card`:

| Reason string | Meaning |
|---|---|
| `no signatures present` | `agent_card.signatures` missing or empty |
| `signature[N] malformed` | `protected` or `signature` field missing |
| `signature[N] protected header not JSON` | base64url-decoded header isn't valid JSON |
| `signature[N] unsupported alg '<alg>'` | only `RS256` is accepted |
| `signature[N] x5c chain missing` | no `x5c` array in protected header |
| `signature[N] x5c does not chain up to any trusted CA` | leaf or intermediate not signed by anything in `ca-chain.cert.pem` |
| `signature[N] does not match canonical payload` | signature math fails — payload tampered or wrong key used |

#### What the Server does internally

1. mTLS handshake (inbound, `CERT_REQUIRED`): validates client cert against `ca-chain.cert.pem`.
2. Reads `agent_card` from body.
3. Calls `verify_signed_card(card, CA_CERT)` — see [§3.1 errors above](#response--jws-validation-failed).
4. Generates `kid` via `_kid_from(card)` (deterministic from `provider.organization` + `name` + 8 hex chars).
5. Inserts into `_registry[kid] = {url, card}` where `url` is whatever the card claimed (in our case, the Adapter's URL after the URL-swap).
6. Returns `{"kid", "agent_id"}`.

→ Implemented in [server.py](server.py) `ServerHandler.do_POST` `/agents` branch.

---

### 3.2 POST /a2a/{kid}/message:send (port 8000, HTTPS + mTLS)

Inbound from Postman (or, in production, from another agent on the Fabric like Infovista's SA Agent). Streams the response as SSE.

#### Request

```
POST https://localhost:8000/a2a/demo-provider--demo-agent-44091b63/message:send
Content-Type: application/json
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/task-t/nl/v1
Accept: text/event-stream
(Postman/caller client cert presented via mTLS)
```

Body: same JSON-RPC envelope as §1.2.

#### Response — success

```http
HTTP/1.1 200 OK
Content-Type: text/event-stream
Cache-Control: no-cache
Connection: keep-alive
```

Body: the SSE stream from the Agent (§1.2 response), piped through Adapter and Server unchanged.

#### Response — kid unknown

```http
HTTP/1.1 404 Not Found
Content-Type: application/json

{ "error": "unknown kid <kid>" }
```

#### Response — downstream Adapter unreachable

```http
HTTP/1.1 502 Bad Gateway
Content-Type: application/json

{ "error": "<exception details>" }
```

#### What the Server does internally

1. mTLS handshake (inbound, `CERT_REQUIRED`).
2. Extracts `kid` from the URL path.
3. Looks up `_registry[kid]` → `{url, card}`. 404 if missing.
4. Opens streaming POST to `{url}/a2a/{kid}/message:send` (i.e. the Adapter's north listener) with the same body.
5. Pipes SSE bytes from the Adapter back to the original caller line by line.

→ Implemented in [server.py](server.py) `ServerHandler.do_POST` `/a2a/.../message:send` branch.

---

### 3.3 Outbound: Server → Adapter (north, mTLS)

Triggered by §3.2:

```
POST https://localhost:8501/a2a/{kid}/message:send
Content-Type: application/json
X-Sender-Kid: server-orchestrator
(Server's Infosys client cert presented via mTLS)
```

Body: same JSON-RPC envelope, passed through.

Expected response: `200 OK` with `Content-Type: text/event-stream` (the SSE stream).

---

## 4. Headers reference

| Header | Where it appears | Purpose |
|---|---|---|
| `Content-Type: application/json` | every JSON request | content negotiation |
| `Content-Type: text/event-stream` | SSE responses | tells the client to keep the connection open and parse events |
| `Cache-Control: no-cache` | SSE responses | prevent intermediaries from buffering |
| `Connection: keep-alive` | SSE responses | keep socket open across multiple events |
| `X-Accel-Buffering: no` | SSE responses | nginx-specific hint to disable proxy buffering (no-op for our stdlib server but harmless) |
| `A2A-Extensions: <uri>` | requests | activates a specific A2A-T extension profile per [spec §3](../A2A-T/docs/specification.md) |
| `X-Sender-Kid: <kid>` | outbound forwards | identifies the immediate sender (Server → Adapter, Adapter → Agent) for routing/auditing |
| `Accept: text/event-stream` | inbound delegate requests | tells the Server you want the streaming variant |

---

## 5. URL conventions

| URL piece | Meaning |
|---|---|
| `/agents` (plural) | the registry endpoint — POST to register, supports search/list/etc. in the full spec |
| `/a2a/{kid}/...` | A2A protocol routing — `kid` identifies the target agent, the suffix is the JSON-RPC method (e.g. `message:send`, `message:stream`, `tasks/{id}:cancel`) |
| `/a2a` (no kid) | a single agent's own A2A endpoint, only reachable behind the Adapter — no kid because the agent is itself |
| `/register` | NOT a standard A2A-T endpoint; demo-only — kicks off the registration flow without requiring Postman to construct a full Agent Card |
| `/callbacks` | NOT a standard A2A-T endpoint; was used in early variants for async progress reports, now superseded by SSE on the same connection |

---

## 6. JSON-RPC envelope key fields

The `params.message` object that lives inside `/a2a` and `/a2a/{kid}/message:send` requests follows the [A2A core Message proto](../A2A-T/specification/a2a.proto):

| Field | Required | Meaning |
|---|---|---|
| `messageId` | yes | unique ID of this message |
| `role` | yes | `ROLE_USER` (caller) or `ROLE_AGENT` (responder) |
| `parts` | yes | array of one or more `Part` objects (see §7) |
| `extensions` | optional | array of extension URIs active for this message |
| `metadata` | optional | message-level metadata (rarely used here — Task-T metadata lives on parts) |
| `contextId`, `taskId`, `referenceTaskIds` | optional | for stitching messages into multi-turn conversations |

---

## 7. Part shapes inside `parts[]`

Each part is one of four shapes:

```json
// text part
{ "text": "<string>",        "media_type": "text/plain",   "metadata": { /* Task-T here */ } }

// data part (structured JSON)
{ "data": { /* any JSON */ }, "media_type": "application/json" }

// raw part (binary file inline)
{ "raw": "<base64 bytes>",   "filename": "file.bin",       "media_type": "application/octet-stream" }

// url part (file by reference)
{ "url": "https://...",      "filename": "file.pcap",      "media_type": "application/vnd.tcpdump.pcap" }
```

The Task-T extension metadata can attach to **any** part type via the `metadata` map keyed by the Task-T URI:

```json
"metadata": {
  "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
    "taskDescription": "<free text>",
    "targetType": "TELECOM_TASK_TYPE_FAULT_MANAGEMENT",
    "constraints": { "priority": "TASK_PRIORITY_HIGH", "time_limit": "PT2H" },
    "targetObject": { "identifier": "INC-001", "objectType": "incident" }
  }
}
```

---

## 8. Variant-specific URL differences

The shapes above are identical across all four variants. Only the URLs change:

| Variant | Server URL | Adapter URL | Agent URL |
|---|---|---|---|
| [proxy_flow-plainhttp](../proxy_flow-plainhttp/) | `http://localhost:8000` | `http://localhost:8500` | `http://localhost:9001` |
| [proxy_flow_mtls_self_signed](../proxy_flow_mtls_self_signed/) | `https://localhost:8000` (mTLS, self-signed CA) | `https://localhost:8500` (mTLS) | `http://localhost:9001` |
| [proxy_flow](.) (this folder) | `https://localhost:8000` (mTLS, Catalyst CA) | south `http://localhost:8500`, north `https://localhost:8501` (mTLS) | `http://localhost:9001` |
| [proxy_flow_real_fabric](../proxy_flow_real_fabric/) | `https://agent-fabric-api.boyle-rc.org` (real Fabric, no local Server) | south `http://<adapter-host>:8500`, north `https://<adapter-host>:8501` (mTLS) | `http://localhost:9001` |
