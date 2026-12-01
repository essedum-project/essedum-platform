# ui_gateway — UI-facing gateway

Runs on the GCP VM. The UI calls **only this service**; it handles OAuth and
proxies to the AWS ALB → agent_proxy on the user's behalf.

```
 UI (browser) ──► ui_gateway :9000 ──► AWS ALB :443
                                   ├─ /oauth2/token  → auth_service :8084
                                   └─ /agents, /conversations,
                                      /execution-history, /get-execution-status,
                                      /conversations/stream → agent_proxy :8082
```

## Endpoints exposed to the UI

| UI calls | Forwards to (ALB) | Notes |
|---|---|---|
| `GET /healthz` | — | liveness |
| `GET /api/agents` | `/agents` | |
| `GET /api/agents/by-url?url=` | `/agents/by-url` | |
| `GET /api/conversations` | `/conversations` | filters: `task_id`, `req_type`, `state`, `kid`, `agent_id`, `agent_status`, `limit`, `offset` |
| `GET /api/execution-history` | `/execution-history` | filters: `context_id`, `task_id`, `kid`, `agent_id`, `execution_status`, `limit`, `offset` |
| `GET /api/execution-status?kid=` | `/get-execution-status` | |
| `GET /api/conversations/stream?context_id=` | `/conversations/stream` | SSE pass-through with 15 s keep-alive |

Bearer token is attached server-side. The UI never sees it.

## Run

```bash
cd ui_gateway
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env       # then edit UIGW_ALB_BASE
uvicorn main:app --host 0.0.0.0 --port 9000
```

## Smoke test (from anywhere that can reach the gateway)

```bash
GW=http://<gcp-vm>:9000
KID=infosys--infosys-network-triaging-agent-c1989910

curl -sS "$GW/healthz"                              | jq .
curl -sS "$GW/api/agents"                           | jq .
curl -sS "$GW/api/execution-history?kid=$KID"       | jq .
curl -sS "$GW/api/execution-status?kid=$KID"        | jq .
curl -sS -N "$GW/api/conversations/stream?context_id=ctx-d9136c3c"
```

## Token cache

`access_token` is fetched once via `POST {ALB}/oauth2/token` (`client_credentials`),
cached in memory, refreshed automatically `UIGW_TOKEN_REFRESH_SKEW` seconds
(default 60) before `exp`. On any upstream 401 the gateway re-fetches once and
retries the call.

## CORS

Set `UIGW_CORS_ORIGINS=https://ui.example.com,https://other.example.com` in
production. `*` is for local dev only and is incompatible with credentialed
cookie sessions.

## Notes

* Token endpoint discovery: the gateway assumes the ALB exposes
  `/oauth2/token` on the default port. If your ALB routes `/oauth2/*` to
  auth_service :8084 via a path-based listener rule, this works as-is.
* The SSE pass-through emits `: ping\n\n` every 15 s so neither ALB
  (default idle 60 s) nor any intermediate proxy times out the connection.
* Stateless — no cookies, no session store. If you later add per-user login
  for the UI, layer a session cookie on top and look up the token from a
  per-user cache instead of the single global `_TOKEN`.
