# Registration and Task Delegation — Walkthrough

Two flows that the [proxy_flow](.) demo exercises end-to-end, both shown step-by-step with the exact files and line ranges that implement each step.

> **Variant in use:** Catalyst-cert.
> Cert material lives in [../A2A-T/certs/infosys/](../A2A-T/certs/infosys/) (Huawei Catalyst CA chain, Infosys leaf). The CA trust bundle is the local concatenation [ca-chain.cert.pem](ca-chain.cert.pem) (intermediate + root).
> The Catalyst leaf has `EKU=clientAuth` only, so the demo runs **asymmetric mTLS**: clients always present and authenticate their cert to servers, but the outbound (client) side does **not** verify the peer's server cert. Server-side client-cert validation remains strict.
> For the matching self-signed working snapshot see [../proxy_flow_mtls_self_signed/](../proxy_flow_mtls_self_signed/) — same flows, same code structure, different cert material.

## Architecture recap

```
Postman/curl                                    External caller
     │  HTTPS + mTLS (Postman client cert)
     ▼
┌──────────────────────────────────────────────────────────────┐
│  Server  (:8000  HTTPS + mTLS)                                │
│      server.py                                                │
└──────────────────────────────────────────────────────────────┘
     ▲                                       ▲
     │ HTTPS + mTLS                          │ HTTPS + mTLS
     │ (Adapter registers)                   │ (Server forwards delegate)
     ▼                                       ▼
┌──────────────────────────────────────────────────────────────┐
│  Adapter NORTH  (:8501  HTTPS + mTLS)   ◀── server traffic    │
│  Adapter SOUTH  (:8500  HTTP)           ◀── agent traffic     │
│      adapter.py                                               │
└──────────────────────────────────────────────────────────────┘
     ▲                                       │
     │ HTTP                                  │ HTTP
     │ (Agent registers)                     │ (Adapter forwards delegate)
     │                                       ▼
┌──────────────────────────────────────────────────────────────┐
│  Agent  (:9001  HTTP)                                          │
│      agent.py                                                  │
└──────────────────────────────────────────────────────────────┘
```

Three independent state stores get touched along the way:

| Component | Variable | What it remembers |
|---|---|---|
| Server | `_registry` | `kid -> { url: <Adapter's URL>, card }` |
| Adapter | `_routes` | `kid -> <Agent's real URL>` |
| Agent | `MY_KID` | the kid the Fabric assigned to it |

---

## 1. What happens when we register an agent

### Trigger

Postman or curl sends a single empty POST to the Agent:

```
POST http://localhost:9001/register
```

No body — the Agent owns its own identity, the external caller just triggers the registration.

### Sequence diagram

```
Postman                Agent                       Adapter (south, http)       Adapter (north, mTLS)       Server (mTLS)
   │                     │                                │                            │                          │
   ├─POST /register─────▶│                                │                            │                          │
   │                     │ build agent_card               │                            │                          │
   │                     │ POST /agents ──────────────────▶                            │                          │
   │                     │                                │ save agent_url             │                          │
   │                     │                                │ swap URL in card           │                          │
   │                     │                                │ JWS-sign card              │                          │
   │                     │                                ├──── POST /agents (mTLS) ───▶                          │
   │                     │                                │                            │ mTLS handshake           │
   │                     │                                │                            │ verify JWS               │
   │                     │                                │                            │ generate kid             │
   │                     │                                │                            │ store in _registry       │
   │                     │                                │                            ◀────── 200 {"kid": ...} ──┤
   │                     │                                │ store kid in _routes       │                          │
   │                     │                                ◀── 200 {"kid": ...} ────────┤                          │
   │                     │ store MY_KID                   │                            │                          │
   │                     ◀── 200 {"kid": ...} ────────────┤                            │                          │
   ◀──── 200 {"kid": ...}┤                                │                            │                          │
```

### Step-by-step

**Step 1.** External caller hits `POST /register` on the Agent.

→ [agent.py](agent.py) `AgentHandler.do_POST` dispatches to the `/register` branch and calls `register_with_adapter()`.

**Step 2.** Agent builds its Agent Card and the surrounding registration payload.

```json
{
  "agent_card": {
    "name": "Demo Agent",
    "provider": { "organization": "Demo-Provider" },
    "skills": [{"id":"fault-diagnosis","name":"Fault Diagnosis","tags":["fault","RAN"]}],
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
      "url": "http://localhost:9001"
    }
  }
}
```

Both URL fields point at the Agent's real listening address.

→ Implemented in [agent.py](agent.py) `register_with_adapter()`.

**Step 3.** Agent sends the payload to the Adapter's south listener.

```
POST http://localhost:8500/agents
Content-Type: application/json
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1
```

This leg is **plain HTTP** by design — the Adapter↔Agent leg is treated as inside-the-trust-boundary.

**Step 4.** Adapter remembers the Agent's real URL, then **rewrites** every URL field in the card to its own north address.

```python
agent_url = agent_card["supportedInterfaces"][0]["url"]    # http://localhost:9001
agent_card["supportedInterfaces"][0]["url"] = ADAPTER_NORTH_URL   # https://localhost:8501
body["fabric_profile"]["deployment"]["url"]   = ADAPTER_NORTH_URL
```

After this swap, **the Server has no way to learn the Agent's real URL** from anything that travels north — every reference has been replaced with the Adapter's HTTPS endpoint. This is the trick that makes the Adapter act as a transparent proxy.

→ Implemented in [adapter.py](adapter.py) — south `/agents` handler.

**Step 5.** Adapter JWS-signs the rewritten card.

```python
agent_card["signatures"] = [sign_agent_card(
    agent_card, ADAPTER_CERT, ADAPTER_KEY,
    chain_paths=[INTERMEDIATE_CERT],
)]
```

The signature covers the **post-swap** card. The protected header carries `alg: RS256`, `kid: infosys` (from the Infosys leaf cert's CN), and **two** certs in `x5c`: the Infosys leaf and the Huawei Catalyst Intermediate CA. Format and algorithm are JWS Flattened JSON Serialization (RFC 7515). Including the intermediate in `x5c` lets a verifier that only trusts the root build the full path.

If anyone — even the Server itself — re-edits the card after this point, the signature breaks.

→ Implemented in [jws.py](jws.py) `sign_agent_card()`.

**Step 6.** Adapter sends the signed body to the Server over (asymmetric) mTLS.

```
POST https://localhost:8000/agents
```

The TLS handshake performs **server-side** cert validation against [ca-chain.cert.pem](ca-chain.cert.pem) (intermediate + root):

- The Server requires the Adapter to present a cert chained to a trust anchor in `ca-chain.cert.pem`. The Adapter presents `infosys.cert.pem`; chain validates against the Catalyst intermediate inside the bundle. **Client identity is enforced.**
- The Adapter's client context has `verify_mode = CERT_NONE` — it does NOT verify the Server's cert. (The Catalyst leaf's `EKU=clientAuth`-only would otherwise be rejected as a server cert.)

Net effect: the Server confidently authenticates the Adapter; the Adapter trusts the Server's identity implicitly. This is a deliberate demo simplification with the Catalyst certs — see the variant note at the top.

→ Implemented in [adapter.py](adapter.py) `_proxy_post_json` and the `_client_ssl_context()` / `_server_ssl_context()` helpers in both [server.py](server.py) and [adapter.py](adapter.py).

**Step 7.** Server verifies the JWS — the second, independent integrity check.

```python
ok, reason = verify_signed_card(card, CA_CERT)
if not ok:
    return 400, {"detail": "signature_invalid", "reason": reason}
```

`verify_signed_card()` ([jws.py](jws.py)):

1. Decodes the protected header from base64url-JSON.
2. Confirms `alg == "RS256"`.
3. Walks the `x5c` chain: each cert must be signed by the next, and the last must be signed by **any** cert in the trust bundle [ca-chain.cert.pem](ca-chain.cert.pem) (intermediate or root). Trust-anchor certs that also appear inside `x5c` are stripped first so the verifier doesn't try to validate a self-signed loop.
4. Recomputes the canonical payload from the received card (`sort_keys=True`, `separators=(",", ":")`, signatures field stripped).
5. Builds the signing input `protected_b64 + "." + payload_b64`.
6. Verifies the signature with the leaf cert's public key.

Any failure aborts with HTTP 400 and a `signature_invalid` reason.

**Step 8.** Server generates a routing key and stores the registration.

```python
kid = _kid_from(card)               # "demo-provider--demo-agent-44091b63"
_registry[kid] = {"url": url, "card": card}
```

Where `url` is the value pulled from `card.supportedInterfaces[0].url` — which after Step 4 is **the Adapter's URL** (`https://localhost:8501`), not the Agent's. The Server has now committed to reaching this agent through the Adapter.

The `kid` format `<org-slug>--<name-slug>-<8hex>` is the canonical A2A-T identifier.

→ Implemented in [server.py](server.py) `/agents` handler.

**Step 9.** Response cascades back through the chain.

```json
{ "kid": "demo-provider--demo-agent-44091b63", "agent_id": "demo-provider--demo-agent-44091b63" }
```

As the response travels back:

- **Adapter** receives the kid and writes its own routing entry: `_routes[kid] = "http://localhost:9001"` (the Agent's real URL it saved in Step 4 *before* the swap).
- **Agent** receives the kid and stores it globally as `MY_KID`.
- **Postman/curl** receives the kid.

### State after a successful registration

Three pieces of state now exist across the system:

| Where | Key | Value |
|---|---|---|
| `_registry` in Server | `kid` | `{ url: "https://localhost:8501", card: {...with adapter URLs and signatures...} }` |
| `_routes` in Adapter | `kid` | `"http://localhost:9001"` (the Agent's real URL) |
| `MY_KID` in Agent | (global) | `kid` |

This is the routing fabric that the **delegate** flow relies on.

### What you see in the logs

```
[AGENT]   Registered via Adapter  kid=demo-provider--demo-agent-9c386224
[ADAPTER-S] <- Agent    REGISTER  agent_url=http://localhost:9001
[ADAPTER-S]            JWS-signed agent_card (RS256, x5c=leaf+intermediate)
[ADAPTER-S] -> Server   REGISTER  via mTLS  (URL swapped to https://localhost:8501)
[ADAPTER-S]                  routing  kid=demo-provider--demo-agent-9c386224 -> http://localhost:9001
[SERVER]  REGISTER  peer=infosys  kid=demo-provider--demo-agent-9c386224  via=https://localhost:8501  jws=OK
```

Note `peer=infosys` — the Server reads the CN out of the cert the Adapter presented. With the Catalyst Infosys cert that CN is `infosys`. (Under the self-signed variant it was `adapter.localhost`.)

---

## 2. What happens when we delegate a task to an agent

### Trigger

Postman sends a JSON-RPC `message/send` request to the Server, addressed to a specific `kid`:

```
POST https://localhost:8000/a2a/demo-provider--demo-agent-44091b63/message:send
Content-Type: application/json
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/task-t/nl/v1
Accept: text/event-stream
```

The body is a JSON-RPC envelope wrapping an A2A `Message` whose `parts` carry Task-T extension metadata. The same body shape is used regardless of whether the part is text, JSON data, or a mix.

### Sequence diagram

```
Postman              Server (mTLS)            Adapter (north, mTLS)        Agent (HTTP)
   │                     │                          │                         │
   ├─POST /a2a/kid/...──▶│                          │                         │
   │ (mTLS handshake)    │ lookup kid in _registry  │                         │
   │                     │ get Adapter URL          │                         │
   │                     ├──── POST /a2a/kid/ ──────▶                         │
   │                     │ (mTLS handshake)         │ lookup kid in _routes   │
   │                     │                          │ get Agent URL           │
   │                     │                          ├──── POST /a2a ──────────▶
   │                     │                          │                         │ parse parts
   │                     │                          │                         │ classify type
   │                     │                          │                         │ extract Task-T
   │                     │                          │                         │ open SSE response
   │                     │                          │ ◀──── event: ack ───────┤
   │ ◀──── event: ack ───┤ ◀── event: ack ──────────┤                         │
   │                     │                          │ ◀── event: status (1) ──┤  (after 1s)
   │ ◀ event: status (1) ┤ ◀ event: status (1) ────┤                         │
   │                     │                          │ ◀── event: status (2) ──┤  (after 1s)
   │ ◀ event: status (2) ┤ ◀ event: status (2) ────┤                         │
   │                     │                          │ ◀── event: completed ───┤  (after 1s)
   │ ◀ event: completed ─┤ ◀ event: completed ─────┤                         │
   │                     │                          │                         │ close stream
```

Each event line travels through three processes within milliseconds. Total elapsed time is dominated by the three `time.sleep(1)` calls inside the Agent.

### Step-by-step

**Step 1.** Postman opens an mTLS connection to the Server.

Postman presents the Infosys provider cert via either `infosys.p12` (PKCS#12, blank passphrase) or the separate PEMs `infosys.cert.pem` + `infosys.key.pem`, configured under **Settings → Certificates → Add Certificate** for host `localhost:8000`. The Server validates the cert against [ca-chain.cert.pem](ca-chain.cert.pem). If validation fails the request never reaches the application code.

Postman also needs **SSL certificate verification: OFF** on each request — the Catalyst CA isn't in Postman's default trust store and the cert has no `localhost` SAN. This only disables Postman's verification of the Server cert; the client cert Postman presents is still authenticated by the Server.

**Step 2.** Server receives the POST and looks up the `kid` in its registry.

```python
kid = path.split("/")[2]            # "demo-provider--demo-agent-44091b63"
entry = _registry.get(kid)
# entry["url"] -> "https://localhost:8501"
```

If the kid is unknown the Server returns `404 unknown kid`. The kid was put into `_registry` during registration Step 8.

→ Implemented in [server.py](server.py) `/a2a/{kid}/message:send` branch.

**Step 3.** Server forwards the request to the Adapter's north listener over a new mTLS connection.

```
POST https://localhost:8501/a2a/{kid}/message:send
X-Sender-Kid: server-orchestrator
```

The Server uses `infosys.cert.pem` as a client cert this time. The Adapter's inbound handler verifies the cert chains to the trust bundle (intermediate or root). The Server itself does **not** verify the Adapter's server cert (`CERT_NONE` on the outbound client context) — same asymmetric mTLS as Step 6 of registration. The Server requests `text/event-stream` and the body is the JSON-RPC envelope from Postman, passed through unchanged.

The Server keeps its connection to Postman open; bytes that come back from the Adapter will be relayed live.

**Step 4.** Adapter (north) receives the delegate and looks up the Agent's real URL.

```python
kid = path.split("/")[2]
agent_url = _routes.get(kid)        # "http://localhost:9001"
```

If the kid is not in `_routes` the Adapter returns `404`. The kid was put into `_routes` during registration Step 9.

→ Implemented in [adapter.py](adapter.py) — north `/a2a/{kid}/message:send` branch.

**Step 5.** Adapter forwards the request to the Agent over **plain HTTP**.

```
POST http://localhost:9001/a2a
```

Note two things:

- The path is just `/a2a`, not `/a2a/{kid}/message:send`. The Agent has only one endpoint and doesn't need to know its own kid in the URL.
- This leg is plain HTTP — the Adapter↔Agent leg is intentionally not mTLS.

The Adapter keeps its inbound connection from the Server open and its outbound connection to the Agent open; it will pump bytes between them.

**Step 6.** Agent parses the incoming message and classifies each part.

```python
for idx, part in enumerate(parts):
    if "text" in part: text_parts.append(part["text"])
    elif "data" in part: data_parts.append(part["data"])
    elif "raw"  in part: raw_parts.append(...)
    elif "url"  in part: url_parts.append(...)
    task_data = parse_extension_metadata(part, TASK_T_NL_URI)
    if task_data: task = deserialize_telecom_task(task_data)
```

The Agent logs each part with its type, MIME, and a value preview. Task-T metadata is extracted into a typed `TelecomTask` for validation.

→ Implemented in [agent.py](agent.py) `/a2a` handler.

**Step 7.** Agent opens the SSE response and allocates canonical IDs.

```
HTTP/1.1 200 OK
Content-Type: text/event-stream
Cache-Control: no-cache
Connection: keep-alive
```

The connection stays open. The Agent allocates a fresh `task_id` and a `context_id` (using the inbound `message.context_id` if present), then writes one **`TaskStatusUpdateEvent`** ([a2a.proto:296](../A2A-T/specification/a2a.proto#L296)) per progress checkpoint over the next ~3 seconds.

Every frame uses `event: status-update` and a `data:` payload of the canonical shape:

```json
{
  "task_id":    "<task id>",
  "context_id": "<context id>",
  "status": {
    "state":     "<TaskState enum>",
    "timestamp": "<ISO 8601 UTC>",
    "message": {
      "message_id": "<msg id>",
      "role":       "ROLE_AGENT",
      "task_id":    "<task id>",
      "context_id": "<context id>",
      "parts": [{ "text": "<progress note>" }]
    }
  },
  "metadata": { /* optional per-event extras */ }
}
```

Terminal-ness is signalled by `status.state` being `TASK_STATE_COMPLETED` / `FAILED` / `CANCELED` / `REJECTED` — there's no separate `final` boolean.

**Step 8.** Agent emits the SUBMITTED frame immediately.

```
event: status-update
data: {"task_id":"task-abc12345","context_id":"ctx-xyz98765","status":{"state":"TASK_STATE_SUBMITTED","timestamp":"2026-05-14T10:15:30Z","message":{"message_id":"msg-...","role":"ROLE_AGENT","task_id":"task-abc12345","context_id":"ctx-xyz98765","parts":[{"text":"Task acknowledged"}]}},"metadata":{"in_reply_to":"msg-postman-1"}}
```

The `metadata.in_reply_to` carries the caller's original `messageId` for correlation.

**Step 9.** Agent emits two WORKING frames one second apart.

```
event: status-update
data: {"task_id":"task-abc12345","context_id":"ctx-xyz98765","status":{"state":"TASK_STATE_WORKING","timestamp":"2026-05-14T10:15:31Z","message":{...,"parts":[{"text":"Update 1: collecting alarms from RAN OSS"}]}}}

event: status-update
data: {"task_id":"task-abc12345","context_id":"ctx-xyz98765","status":{"state":"TASK_STATE_WORKING","timestamp":"2026-05-14T10:15:32Z","message":{...,"parts":[{"text":"Update 2: correlating alarms with CM and PM data"}]}}}
```

In real life these would correspond to actual progress milestones (alarm fetched, KPI evaluated, ML model invoked, etc.).

**Step 10.** Agent emits the terminal COMPLETED frame and closes the stream.

```
event: status-update
data: {
  "task_id":    "task-abc12345",
  "context_id": "ctx-xyz98765",
  "status": {
    "state":     "TASK_STATE_COMPLETED",
    "timestamp": "2026-05-14T10:15:33Z",
    "message": {
      "message_id": "msg-...",
      "role":       "ROLE_AGENT",
      "task_id":    "task-abc12345",
      "context_id": "ctx-xyz98765",
      "parts": [{ "text": "Root cause: hardware fault on DUB-RAN-042 (RF unit)" }]
    }
  },
  "metadata": {
    "evidence": {
      "summary":    "received 1 part(s): 1 text, 0 data, 0 raw, 0 url",
      "text_parts": ["Diagnose fault on cell site DUB-RAN-042"],
      "data_parts": [],
      "raw_parts":  [],
      "url_parts":  []
    }
  }
}
```

The `metadata.evidence` block echoes what the Agent received — proof that structured data (including JSON `data` parts) flowed through the proxy intact. Because `evidence` is in `TaskStatusUpdateEvent.metadata`, it remains canonical (the spec allows arbitrary per-event metadata).

**Step 11.** Each event passes through Adapter and Server as it arrives.

Both proxies do the same thing: iterate over response lines from upstream and write them straight to their own downstream response, flushing after each line.

```python
for raw_line in upstream:
    self.wfile.write(raw_line)
    self.wfile.flush()
```

Server logs `[SERVER]  <- Adapter (stream) status=TASK_STATUS_WORKING ...`, Adapter logs `[ADAPTER-N] <- Agent (stream) status=...`. By the time Postman renders an event it has been touched by three processes.

**Step 12.** Connections close cleanly once the Agent finishes.

The Agent's handler returns; its socket closes. The Adapter's `for raw_line in upstream` loop terminates; the Adapter writes any trailing bytes and returns. The Server's loop terminates the same way. Postman sees the stream end.

### State after a successful delegation

Nothing persistent is added to any of the three components. The registration state from earlier is unchanged. The conversation lived entirely on three open sockets that have now been released.

### What you see in the logs

```
[SERVER]  DELEGATE  peer=infosys  kid=demo-provider--demo-agent-9c386224  streaming via https://localhost:8501
[ADAPTER-N] <- Server (mTLS, peer=infosys)  DELEGATE  kid=demo-provider--demo-agent-9c386224
[ADAPTER-N] -> Agent (HTTP)              DELEGATE  streaming from http://localhost:9001/a2a
[AGENT]            part[0] type=text   media=text/plain          value='Catalyst smoke'
[AGENT]   <- Adapter  DELEGATE  desc='Smoke' ... priority=TaskPriority.HIGH
[AGENT]   -> stream  ack  inReplyTo=msg-cat-1
[ADAPTER-N] <- Agent (stream)  status=TASK_STATUS_SUBMITTED     text='Task acknowledged'
[ADAPTER-N] -> Server (stream) relaying
[SERVER]  <- Adapter (stream) status=TASK_STATUS_SUBMITTED     text='Task acknowledged'
[AGENT]   -> stream  WORKING  Update 1
[ADAPTER-N] <- Agent (stream)  status=TASK_STATUS_WORKING       text='Update 1: collecting alarms from RAN OSS'
[SERVER]  <- Adapter (stream) status=TASK_STATUS_WORKING       text='Update 1: collecting alarms from RAN OSS'
... (Update 2 same pattern) ...
[AGENT]   -> stream  COMPLETED  (stream closed)
[SERVER]  <- Adapter (stream) status=TASK_STATUS_COMPLETED     text='Root cause: hardware fault on DUB-RAN-042 (RF unit)'
```

`peer=infosys` everywhere — Postman, Server, and Adapter are all presenting the same Infosys identity (single-cert demo simplification). In a multi-provider deployment each peer would show its own CN.

---

## Cross-cutting: security checks per flow

| Check | Where it runs | What it guarantees | Registration | Delegation |
|---|---|---|---|---|
| mTLS — server validates client cert | Inbound TLS handshake on the Server (`:8000`) and Adapter-north (`:8501`) | Connecting peer holds a cert chained to a trust anchor in [ca-chain.cert.pem](ca-chain.cert.pem) (Catalyst intermediate or root) | Adapter→Server | Postman→Server, Server→Adapter |
| mTLS — client validates server cert | Outbound TLS handshake on Adapter and Server | (disabled in this variant: `verify_mode = CERT_NONE` because the Catalyst leaf has `EKU=clientAuth` only) | n/a | n/a |
| JWS verification | Server `/agents` handler | The body bytes are exactly what the holder of the leaf cert signed | Adapter→Server registration body | not applied (delegate body is not signed in this demo) |

mTLS protects the channel; JWS protects the bytes. With the Catalyst certs, only the **server-side** half of mTLS is fully strict — sufficient to authenticate every connecting peer because the Server and Adapter-north both demand and validate a client cert. The asymmetry is documented; the JWS layer also stays in place and remains symmetric (both sides recompute and check the signature math).

---

## How the two flows depend on each other

The registration flow's job is to write the routing tables that the delegate flow reads:

| Used during delegate | Written during registration |
|---|---|
| Server's `_registry[kid].url` (used in Step 3 of delegate) | Step 8 of registration |
| Adapter's `_routes[kid]` (used in Step 4 of delegate) | Step 9 of registration |

If you try to delegate to a kid that was never registered, the Server returns `404 unknown kid` at Step 2 of delegation — the lookup misses.

---

## File-by-file responsibility map

| File | Registration role | Delegation role |
|---|---|---|
| [server.py](server.py) | mTLS listener; JWS verifier; kid generator; `_registry` writer | mTLS listener; `_registry` lookup; mTLS client to Adapter; SSE pipe |
| [adapter.py](adapter.py) | URL swapper; JWS signer; `_routes` writer; mTLS client to Server | mTLS listener (north); `_routes` lookup; HTTP client to Agent; SSE pipe |
| [agent.py](agent.py) | Card builder; HTTP client to Adapter; stores `MY_KID` | HTTP listener; part classifier; SSE emitter |
| [jws.py](jws.py) | `sign_agent_card`, `verify_signed_card` (multi-anchor trust bundle) | not used |
| [ca-chain.cert.pem](ca-chain.cert.pem) | trust bundle (Catalyst intermediate + root, concatenated) | trust bundle (same) |
| [../A2A-T/certs/infosys/](../A2A-T/certs/infosys/) | Infosys leaf + key (Adapter & Server identity) | Infosys leaf + key (also used by Postman) |

There is no `generate_certs.py` in this variant — cert material comes from the A2A-T bundle.

---

## Differences vs the self-signed variant

If you switch between [.](.) (this folder, Catalyst certs) and [../proxy_flow_mtls_self_signed/](../proxy_flow_mtls_self_signed/) (self-signed), these are the only behavioural changes:

| | This (Catalyst) | Self-signed |
|---|---|---|
| Cert source | `A2A-T/certs/infosys/` (Catalyst-issued) | locally generated via `generate_certs.py` |
| Trust bundle | `ca-chain.cert.pem` (intermediate + root) | `certs/ca.cert.pem` |
| `x5c` chain in JWS | `[leaf, intermediate]` | `[leaf]` |
| Outbound mTLS (client validates server) | `CERT_NONE` (Catalyst leaf is `clientAuth` only) | `CERT_REQUIRED` (fully symmetric mTLS) |
| Server log `peer=` value | `infosys` (the cert CN) | `adapter.localhost` / `postman.localhost` etc. |
| Postman client cert | `infosys.p12` (passphrase blank) | `postman.cert.pem` + `postman.key.pem` |

Everything else — the URL-swap, the JWS algorithm, the routing tables, the SSE event format, the part classifier — is identical line-for-line.
