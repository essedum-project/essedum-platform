# adapter-gcp

A2A-T Fabric **auth-bridge proxy**, hosted on GCP. The agent runs in an
environment with no Fabric connectivity; the adapter holds the mTLS cert
bundle, terminates mTLS from the Fabric, and bridges two authentication
schemes:

- **Adapter ↔ Fabric**: mTLS (X.509 client cert from `../A2A-T/certs/infosys.zip`)
- **Adapter ↔ Agent**: OAuth2 bearer token (`Authorization: Bearer <token>`)

Bodies are passed through verbatim on every route. The adapter does not parse,
modify, or schema-validate A2A-T payloads.

## Topology

```
            (no client cert)                   (mTLS)
  ┌──────┐  Authorization: Bearer  ┌─────────┐                ┌────────┐
  │Agent │ ───────────────────────>│ Adapter │ ─────────────> │ Fabric │
  │      │ <───────────────────────│         │ <───────────── │        │
  └──────┘   (plain TLS)           └─────────┘    (mTLS)      └────────┘
```

## The three APIs (plus `/healthz`)

| # | Method | Path             | Caller   | Inbound auth                | Outbound auth                          | Forwards to                                    |
|---|--------|------------------|----------|-----------------------------|----------------------------------------|------------------------------------------------|
| 0 | GET    | `/healthz`       | any      | —                           | —                                      | —                                              |
| 1 | POST   | `/register`      | agent    | plain TLS (no client cert)  | **mTLS** (adapter cert + CA chain)     | `{FABRIC_BASE_URL}/fabric/v1/agents`           |
| 2 | POST   | `/message:send`  | Fabric   | **mTLS** (terminated here)  | OAuth2 bearer (`A2AT_AGENT_BEARER_TOKEN`) | `A2AT_AGENT_CALLBACK_URL`                     |
| 3 | POST   | `/task/update`   | agent    | plain TLS                   | **mTLS**                               | `{FABRIC_BASE_URL}/message:send`               |

Per-endpoint logic:

- **`/register`** — agent posts its agent card (with adapter URL as the
  agent's deployment URL so the Fabric routes tasks back here). Adapter
  forwards body+headers verbatim to the Fabric registration endpoint with
  mTLS attached. Fabric's `agentId`/`fabricConfig` response is returned
  verbatim to the agent.
- **`/message:send`** — Fabric POSTs an A2A-T task envelope. uvicorn
  terminates the inbound mTLS connection. Body is forwarded verbatim to
  `A2AT_AGENT_CALLBACK_URL`, with `Authorization: Bearer ${A2AT_AGENT_BEARER_TOKEN}`
  added when the token env var is set.
- **`/task/update`** — agent posts a status update (interim or final). The
  body carries `task.status.state` per the A2A `TaskState` enum (`Submitted`,
  `Working`, `Completed`, `Failed`, `Canceled`, `InputRequired`, `Rejected`,
  `AuthRequired`). Adapter forwards to the Fabric `/message:send` endpoint
  with mTLS attached.

## Local run

```powershell
# 1. Unpack the cert bundle
Expand-Archive ..\A2A-T\certs\infosys.zip -DestinationPath .\certs -Force

# 2. Install
pip install -e .

# 3. Configure
Copy-Item .env.example .env
# Edit .env: set A2AT_AGENT_CALLBACK_URL and A2AT_AGENT_BEARER_TOKEN

# 4. Run
python -m app.main
```

Liveness check:
```powershell
curl --cacert certs/infosys.ca-chain.pem https://localhost:8443/healthz
```

## Cloud Run

Set `A2AT_INBOUND_TLS_ENABLED=false` (Google's frontend terminates TLS).
Mount the cert bundle as a Secret Manager volume; point `A2AT_CLIENT_CERT`
/ `_KEY` / `_CA_CHAIN` at the mount.

## Configuration

All env vars are prefixed `A2AT_`. See `.env.example` for the full list.

## Notes

- **Inbound auth**: `ssl_cert_reqs=CERT_OPTIONAL`. Fabric's mTLS cert is
  validated against the CA chain when presented; the agent (no cert) can
  connect on the same port. Use network ACLs to restrict who can reach
  `/message:send` vs `/register` / `/task/update`.
- **Bearer token is static.** For rotating tokens (OAuth2 client_credentials
  with short TTL), add a token-cache helper and the corresponding env vars.
- **Single agent.** `A2AT_AGENT_CALLBACK_URL` / `A2AT_AGENT_BEARER_TOKEN` are
  singletons. Multi-tenant deployment would need per-tenant lookup.
