# E2E Test

This repository includes a live end-to-end Fabric test for the cross-domain
fault-management scenario:

```text
tests/fabric_e2e.py
```

The test targets the running Agent Fabric API at:

```text
https://agent-fabric-api.boyle-rc.org/
```

## Prerequisites

- Python 3.10 or newer.
- Network access to `https://agent-fabric-api.boyle-rc.org/`.
- Provider TLS certificates and the intermediate CA certificate on the test
  host, at the exact paths the test expects (see below). These files exist on
  `boyle-rc` — the script exits successfully with a skip message in CI and on
  any host that does not have them.

| File | Path |
|------|------|
| Intermediate CA cert | `/opt/ca/intermediate/certs/intermediate.cert.pem` |
| Test-Provider-1 cert | `/opt/ca/intermediate/certs/Test-Provider-1.cert.pem` |
| Test-Provider-1 key  | `/opt/ca/intermediate/private/Test-Provider-1.key.pem` |
| Test-Provider-2 cert | `/opt/ca/intermediate/certs/Test-Provider-2.cert.pem` |
| Test-Provider-2 key  | `/opt/ca/intermediate/private/Test-Provider-2.key.pem` |
| Test-Provider-3 cert | `/opt/ca/intermediate/certs/Test-Provider-3.cert.pem` |
| Test-Provider-3 key  | `/opt/ca/intermediate/private/Test-Provider-3.key.pem` |

There is no environment variable to configure. The script derives everything
from those fixed paths. If any file is missing, it prints `SKIP` and exits with
status code 0.

## Install Test Dependencies

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e "src/python[dev]"
```

## Run The Test

From the repository root on `boyle-rc`:

```bash
.venv/bin/python tests/fabric_e2e.py
```

Run it from an interactive terminal: the script pauses three times for manual
inspection.

## Security Architecture

The test exercises two layered security mechanisms that the Fabric enforces at
registration time.

### Per-Provider mTLS

Each of the three providers registers its agent using its own TLS client
certificate. The Fabric API is protected by mutual TLS: the client must present
a certificate issued by the Catalyst Intermediate CA.

```mermaid
sequenceDiagram
    participant T as Test (Provider N cert)
    participant F as Agent Fabric API<br/>(boyle-rc.org)
    participant CA as Catalyst Intermediate CA

    T->>F: TLS ClientHello + Provider-N.cert.pem
    F->>CA: Verify client cert chain
    CA-->>F: Chain valid
    F-->>T: TLS established (mTLS)
    T->>F: POST /agents (signed AgentCard)
```

The test builds a separate `ssl.SSLContext` for each provider, loading that
provider's cert and key via `load_cert_chain()`.

### JWS AgentCardSignature

Every registration payload carries a `signatures` array. Each entry is a JWS
flattened JSON Serialization (RFC 7515) over the canonical AgentCard:

```mermaid
flowchart LR
    card["AgentCard dict\n(name, version, provider,\nsupportedInterfaces, skills)"]
    strip["Remove 'signatures' key"]
    canonical["Canonical JSON\njson.dumps(sort_keys=True,\nseparators=(',',':'))"]
    protected["JWS protected header\n{alg: RS256,\n kid: org-CN,\n x5c: [leaf_DER, inter_DER]}"]
    sign["RS256 sign\n(PKCS1v15 + SHA256)"]
    jws_out["JWS Flattened JSON\n{protected: <b64url>,\n signature: <b64url>}"]

    card --> strip --> canonical
    protected --> sign
    canonical --> sign
    sign --> jws_out
```

Key encoding rules:
- `protected` header: base64url-encoded (no padding)
- `x5c` values: **standard base64** of DER bytes (RFC 7515 §4.1.6)
- `signature`: base64url-encoded (no padding)
- Payload is **detached** — the verifier reconstructs it from the received card

The Fabric verifies the signature against the `AGENT_FABRIC_PROVIDER_TRUST_BUNDLE`
(Catalyst Root CA + Intermediate CA bundle). A rejected chain returns `400 x5c_chain_invalid`.

## What The Test Does

The script runs `run_full_scenario()` through five steps plus a pre-flight
cleanup.

```mermaid
sequenceDiagram
    participant T as Test
    participant F as Agent Fabric API
    participant GW as AgentGateway

    Note over T,F: Pre-flight — remove stale E2E agents

    Note over T,F: Step 1 — Register (×3 providers, each with own mTLS + JWS)
    T->>F: POST /agents (Provider-1 mTLS, signed card)
    F-->>T: {agent_id, kid: "test-provider-1--wireless-agent-XXXXXXXX"}
    T->>F: POST /agents (Provider-2 mTLS, signed card)
    F-->>T: {agent_id, kid: "test-provider-2--transport-agent-XXXXXXXX"}
    T->>F: POST /agents (Provider-3 mTLS, signed card)
    F-->>T: {agent_id, kid: "test-provider-3--core-agent-XXXXXXXX"}

    Note over T: Pause 1 — inspect registry

    Note over T,F: Step 2 — Discover Transport agent
    T->>F: POST /agents:search {domain: TRANSPORT, scenario: SERVICE_PROVISIONING}
    F-->>T: [DiscoveredAgent for Transport Agent]

    Note over T,F: Step 3 — Send Task-T fault message
    T->>F: POST /a2a/{transport_kid}/message:send (JSON-RPC)
    F->>GW: Forward to agent.boyle-rc.org:50002
    GW->>T: POST /message:send on Transport stub
    T-->>F: TASK_STATE_SUBMITTED ack

    Note over T,F: Step 4 — Transport replies through Fabric
    T->>F: POST /a2a/{wireless_kid}/message:send (JSON-RPC)
    F->>GW: Forward to agent.boyle-rc.org:50001
    GW->>T: POST /message:send on Wireless stub
    T-->>F: TASK_STATE_SUBMITTED ack

    Note over T: Pause 2 — inspect message / task state

    Note over T,F: Step 5 — Check operational status
    T->>F: GET /agents/{kid}/status (×3)
    F-->>T: {operational_state: AGENT_OPERATIONAL_STATE_ACTIVE}

    Note over T: Pause 3 — confirm cleanup
    T->>F: DELETE /agents/{kid} (×3)
```

### Pre-flight

Lists `GET /agents` and deletes any agent whose card name starts with one of
the E2E test prefixes — leftovers from a previous run that failed before
cleanup. Prevents `409 Conflict` on the `POST /agents` calls that follow.

### Step 1 — Register three domain agents

One per provider, using per-provider mTLS and a JWS-signed agent card:

| Agent | Domain | Scenario | Provider | URL |
|-------|--------|----------|----------|-----|
| Wireless Agent E2E `{run_id}` | `NETWORK_DOMAIN_RAN` | `FAULT_MANAGEMENT` | Test-Provider-1 | `http://agent.boyle-rc.org:50001` |
| Transport Agent E2E `{run_id}` | `NETWORK_DOMAIN_TRANSPORT` | `SERVICE_PROVISIONING` | Test-Provider-2 | `http://agent.boyle-rc.org:50002` |
| Core Agent E2E `{run_id}` | `NETWORK_DOMAIN_CORE` | `SERVICE_ASSURANCE` | Test-Provider-3 | `http://agent.boyle-rc.org:50003` |

The response contains a `kid` — the agent's canonical routing key — with the
pattern `<org-slug>--<name-slug>-<8hex>` (e.g.
`test-provider-1--wireless-agent-e2e-a1b2c3d4`). This `kid` is used as the
routing key for all subsequent requests.

### Pause 1 — after registration

The three agents are live in the registry. Use this window to inspect them via
the API or UI before the test proceeds.

### Step 2 — Discover the Transport agent

`POST /agents:search` filtered by `NETWORK_DOMAIN_TRANSPORT` /
`FUNCTIONAL_SCENARIO_SERVICE_PROVISIONING`. Asserts the Transport Agent
registered in Step 1 appears in the result set (matched by `agent_id`, `kid`,
or name).

### Step 3 — Send a Task-T fault-management message

1. Constructs a `TelecomTask` (fault correlation on link `DUB-TRN-042`, priority
   `HIGH`).
2. Attaches the serialized Task-T payload to a message part using
   `TASK_T_NL_URI` extension metadata.
3. Round-trips the payload through `parse_extension_metadata` and asserts
   `targetType=TELECOM_TASK_TYPE_FAULT_MANAGEMENT`, `priority=TASK_PRIORITY_HIGH`.
4. Wraps the message in a JSON-RPC 2.0 envelope (`method: "a2a.SendMessage"`) and
   POSTs to `POST /a2a/{transport_kid}/message:send`.

**502 handling**: `502 "no backing endpoint"` is treated as transient only while
AgentGateway propagates routing config. The test retries up to 10 times (1 s
apart). If the 502 persists after 10 attempts, the test fails because the
Transport stub should be reachable through the registered backing endpoint.

### Pause 2 — after Task-T delivery

The fault-management message has been built, locally verified, routed to the
Transport stub, and acknowledged. Press Enter to release the Transport stub's
asynchronous reply back to the Wireless stub through the Fabric.

### Step 4 — Receive the Transport reply through Fabric

The Transport stub sends a second JSON-RPC `a2a.SendMessage` request to
`POST /a2a/{wireless_kid}/message:send` using its own provider mTLS context and
`X-Agent-Id: {transport_kid}`. The test waits until the Wireless stub records
that Fabric-routed reply and verifies it carries the original task ID and a
completion message.

### Step 5 — Check agent status

`GET /agents/{kid}/status` for each of the three registered agents. Asserts
`operational_state == AGENT_OPERATIONAL_STATE_ACTIVE`.

### Pause 3 — before cleanup

Final pause before the agents are deleted. Press Enter to clean up, or type
`abort` to stop the cleanup (useful for extended manual inspection).

### Cleanup

`DELETE /agents/{kid}` for each registered agent. `404` responses are ignored
so a partial-failure run still tears down cleanly.

## Interactive Pauses

The script pauses three times and waits for **Enter** (or `abort`) at each.
Run it from an interactive terminal so stdin is available.

## Common Failures

| Symptom | Cause |
|---------|-------|
| Script prints `SKIP` | Provider cert files not found — not on `boyle-rc` |
| `400 x5c_chain_invalid` | Provider cert not issued by the trust bundle configured in `AGENT_FABRIC_PROVIDER_TRUST_BUNDLE` |
| `409 Conflict` on POST /agents | Stale E2E agent not cleaned up; pre-flight normally handles this |
| `EOFError` on pause | Stdin is unavailable — run from an interactive terminal |
| Persistent `502` on message:send | AgentGateway did not create a backing endpoint for the registered stub URL, or the stub URL is not reachable |
