# OAuth-protected agent flow โ€” bring-up guide

End-to-end: **GCP Adapter โ†’ AWS ALB โ†’ agent_proxy (JWT verify) โ†’ agent.py**,
with **auth_service** issuing the JWTs.

## Components

| Service | Location | Port | Role |
|---|---|---|---|
| `auth_service` | `auth_service/main.py` | **8084** | Issues JWTs via `/oauth2/token`, exposes `/oauth2/jwks` |
| `agent_proxy` | `agent_proxy/main.py` | **8082** | Verifies JWT, routes kid โ†’ agent |
| `agent.py` | `proxy_flow/agent.py` | **8086** (was 8082) | The real worker |
| `adapter-gcp` | `adapter-gcp/` | Cloud Run | Now fetches OAuth token + attaches `Bearer` header |

## ALB rules (unchanged, already correct)

| Priority | Path | Target group | Service on 100.88.40.47 |
|---|---|---|---|
| 17 | `/oauth2/*` | TG-TMF-8084 | `auth_service` |
| 19 | `/oauth2/token` | TG-TMF-8084 | `auth_service` |
| default | * | TG-TMF-8082 | `agent_proxy` |

No ALB changes are required.

## Bring-up on `100.88.40.47`

### A. Stop the old single-agent service on :8082

```bash
# Find the old agent.py that listens on 8082
sudo lsof -i :8082
# Stop it (whatever way you started it)
```

### B. Install and start auth_service on :8084

```bash
cd /home/ubuntu/TMF/GIT/TMF/auth_service
pip3 install -r requirements.txt
nohup python3 main.py > auth_service.out 2>&1 &
# Verify
curl http://localhost:8084/healthz
curl http://localhost:8084/oauth2/jwks | jq .
```

### C. Start agent.py on :8086

```bash
cd /home/ubuntu/TMF/GIT/TMF/proxy_flow
AGENT_PORT=8086 nohup python3 agent.py > agent.out 2>&1 &
curl http://localhost:8086/openapi.yaml -o /dev/null -w "HTTP=%{http_code}\n"
```

### D. Start agent_proxy on :8082

All defaults are already hardcoded for this host (jwks=`http://localhost:8084/oauth2/jwks`,
issuer=`http://100.88.40.47:8084`, audience=`isna-catalyst-client`, registry
default=`http://localhost:8086/a2a`). No env vars needed.

```bash
cd /home/ubuntu/TMF/GIT/TMF/agent_proxy
pip3 install -r requirements.txt
nohup python3 main.py > agent_proxy.out 2>&1 &
disown
curl http://localhost:8082/healthz
```

Only override env vars (`PROXY_AUTH_JWKS_URL`, `PROXY_AUTH_ISSUER`,
`PROXY_AUTH_AUDIENCES`, `PROXY_AGENT_REGISTRY`) if you move to a different
host or add more agents to the kid registry.

### E. Smoke-test the full chain locally (no GCP, no ALB)

```bash
# 1. Get a token
TOKEN=$(curl -sS -X POST http://localhost:8084/oauth2/token \
  -u 'isna-catalyst-client:jmfSgtmhZokojgQ51VUd' \
  -d 'grant_type=client_credentials' | jq -r .access_token)

# 2. Call the proxy with the token โ€” it validates and forwards to agent.py
KID="infosys--demo-agent-63cd08a3"
curl -X POST "http://localhost:8082/a2a/$KID/message:send" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"message":{"messageId":"m-1","role":"ROLE_USER","parts":[{"text":"diagnose"}]}}'
```

If you remove the `Authorization` header you should get **401 Unauthorized**
from `agent_proxy`. That proves auth is enforced.

### F. Smoke-test through the ALB

```bash
TOKEN=$(curl -sS -X POST https://tmfdemo.idemo-ppc.com/oauth2/token \
  -u 'isna-catalyst-client:jmfSgtmhZokojgQ51VUd' \
  -d 'grant_type=client_credentials' | jq -r .access_token)

curl -X POST "https://tmfdemo.idemo-ppc.com/a2a/$KID/message:send" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"message":{"messageId":"m-2","role":"ROLE_USER","parts":[{"text":"diagnose"}]}}'
```

## GCP adapter configuration

Set these env vars on the Cloud Run service (`adapter-gcp`):

```bash
# Where the adapter forwards inbound A2A calls (unchanged โ€” still the ALB):
A2AT_AGENT_CALLBACK_URL=https://tmfdemo.idemo-ppc.com/a2a

# NEW: enable OAuth client_credentials. When all three are set, the adapter
# fetches a JWT and attaches `Authorization: Bearer ...` on every outbound call.
A2AT_OAUTH_TOKEN_URL=https://tmfdemo.idemo-ppc.com/oauth2/token
A2AT_OAUTH_CLIENT_ID=isna-catalyst-client
A2AT_OAUTH_CLIENT_SECRET=jmfSgtmhZokojgQ51VUd

# Optional knobs:
A2AT_OAUTH_VERIFY_TLS=true
A2AT_OAUTH_REFRESH_SKEW=60
```

Redeploy. Then any boyle-Fabric โ†’ GCP-adapter call now reaches `agent_proxy`
with a bearer token. The proxy verifies it against `auth_service` JWKs and
forwards (without the bearer) to the local agent.py.

## What changed in the codebase

| File | Change |
|---|---|
| `auth_service/main.py` (new) | OAuth 2.0 authorization server |
| `auth_service/requirements.txt` (new) | Python deps |
| `auth_service/README.md` (new) | Usage |
| `agent_proxy/main.py` (new) | JWT-verifying reverse proxy with kid routing |
| `agent_proxy/requirements.txt` (new) | Python deps |
| `agent_proxy/README.md` (new) | Usage |
| `adapter-gcp/app/oauth_client.py` (new) | Token cache w/ auto-refresh |
| `adapter-gcp/app/config.py` | Added OAUTH_* settings |
| `adapter-gcp/app/main.py` | Wires `OAuthTokenCache` into `app.state.oauth` |
| `adapter-gcp/app/routes/fabric.py` | New `_attach_bearer` helper called by both routes |
| `proxy_flow/agent.py` | `AGENT_PORT` default changed `8082 -> 8086`, env-overridable |

Nothing was removed. Old behaviour is preserved when `OAUTH_TOKEN_URL` is
unset (the adapter falls back to `AGENT_BEARER_TOKEN` or no auth).

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `401 token verification failed: Invalid audience` | Token's `aud` doesn't match `PROXY_AUTH_AUDIENCES` | Set `PROXY_AUTH_AUDIENCES=isna-catalyst-client` |
| `401 ... Invalid issuer` | Token's `iss` doesn't match `PROXY_AUTH_ISSUER` | Match them. Auth service sets `iss=AUTH_ISSUER` (default `http://100.88.40.47:8084`). |
| `503 OAuth token fetch failed` | GCP adapter can't reach `/oauth2/token` | Verify `A2AT_OAUTH_TOKEN_URL`; curl it from Cloud Run; check ALB rule 17/19 |
| `404 no route for POST /a2a` | kid missing from URL or no `default` in `PROXY_AGENT_REGISTRY` | Ensure URL has `/a2a/{kid}/message:send`; add `"default"` entry |
| `502 agent ...` | agent.py not listening on the registry URL | `lsof -i :8086`; restart `agent.py` |
