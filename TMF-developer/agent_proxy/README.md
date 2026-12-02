# agent_proxy

Front-door HTTP service on port **8082**. Sits behind the AWS ALB default rule.

## What it does

1. **Validates the inbound `Authorization: Bearer <JWT>`** using the public keys
   served by `auth_service` (`/oauth2/jwks`).
2. **Routes** the request to the correct downstream agent based on the
   `agent_key` (kid) in the URL path.
3. **Streams** the agent's SSE response back to the caller (pass-through).

## Routes

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `POST` | `/a2a/{agent_key}/message:send` | Bearer required | Aggregate Pattern A |
| `POST` | `/a2a/{agent_key}/message:stream` | Bearer required | Pass-through Pattern B |
| `GET`  | `/healthz` | None | Liveness |
| `*`    | other | โ€” | 404 |

## Configuration (env vars, all prefixed `PROXY_`)

| Var | Default | Purpose |
|---|---|---|
| `PROXY_PORT` | `8082` | Listen port (matches ALB default target) |
| `PROXY_AUTH_JWKS_URL` | `http://localhost:8084/oauth2/jwks` | Where to fetch signing keys |
| `PROXY_AUTH_ISSUER` | `http://100.88.40.47:8084` | Must match `iss` claim in incoming JWTs |
| `PROXY_AUTH_AUDIENCES` | `isna-catalyst-client` | Comma-list of accepted `aud` |
| `PROXY_AGENT_REGISTRY` | `{"default": "http://localhost:8086/a2a"}` | kid โ†’ local URL |

To add per-kid routing once you have multiple agents:
```bash
export PROXY_AGENT_REGISTRY='{
  "infosys--demo-agent-63cd08a3": "http://localhost:8086/a2a",
  "infosys--rca-agent-xyz":        "http://localhost:8087/a2a",
  "infosys--remediation-zzz":      "http://localhost:8088/a2a"
}'
```

## Run

```bash
cd agent_proxy
pip install -r requirements.txt
python main.py
```

## End-to-end test

```bash
# 1. Get a token from auth_service
TOKEN=$(curl -sS -X POST http://localhost:8084/oauth2/token \
  -u 'isna-catalyst-client:jmfSgtmhZokojgQ51VUd' \
  -d 'grant_type=client_credentials' | jq -r .access_token)
echo "$TOKEN"

# 2. Call the proxy (which validates the token and forwards to the agent)
curl -X POST "http://localhost:8082/a2a/infosys--demo-agent-63cd08a3/message:send" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"message":{"messageId":"m-1","role":"ROLE_USER","parts":[{"text":"hello"}]}}'
```

## Where this fits

```
boyle Fabric
   โ”‚  POST /a2a/{kid}/message:send  (mTLS)
   โ–ผ
GCP Adapter
   โ”‚  POST /a2a/{kid}/message:send  Authorization: Bearer <JWT>
   โ–ผ
AWS ALB (default rule)
   โ”‚
   โ–ผ
agent_proxy  :8082  โ”€โ”€โ”€โ”€  /oauth2/jwks  โ”€โ”€โ”€โ–บ  auth_service :8084
   โ”‚                                          (validates JWT here)
   โ–ผ
agent.py     :8086  (the real worker; runs HVS2 phases)
```
