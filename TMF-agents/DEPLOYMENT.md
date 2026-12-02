# Deploying the TMF MCP server and Triaging Agent into Essedum

| Service | Image | Container port | Host port (compose) | Namespace (k8s) |
|---|---|---|---|---|
| `tmf-mcp-server` | `essedum/tmf-mcp-server` | 8800 | `TMF_MCP_PORT` (8800) | `vibe-mcp` |
| `tmf-triaging-agent` | `essedum/tmf-triaging-agent` | 8086 | `TMF_AGENT_PORT` (8086) | `vibe-agents` |

Both host ports are unused by every other service in `docker/docker-compose.yml`
(taken: 1234, 3005, 3030, 3306/3307, 5000-5007, 6333, 8000, 8080-8084, 8092,
8180, 8181, 8501, 9000, 9001, 11434).

## Path A: Docker Compose

```bash
cd docker
cp .env.sample .env          # skip if .env exists; then add the TMF_* block from .env.sample
# set ANTHROPIC_API_KEY and the TMF_* URLs in .env
docker compose build tmf-mcp-server tmf-triaging-agent
docker compose up -d tmf-mcp-server tmf-triaging-agent
```
Note: the compose file keeps `mysql` behind the `infra` profile, so validate or run
with `docker compose --profile infra ...` (the duplicate `profiles:` keys that broke
parsing are fixed).

See "How to check the agents are up" below.

## Path B: Kubernetes / AKS

```bash
export DOCKER_REGISTRY=<registry> IMAGE_TAG=<tag>
cd TMF-agents
docker build -f mcp_server/Dockerfile -t $DOCKER_REGISTRY/tmf-mcp-server:$IMAGE_TAG .
docker build -f new-triaging-agent/Dockerfile -t $DOCKER_REGISTRY/tmf-triaging-agent:$IMAGE_TAG .
docker push $DOCKER_REGISTRY/tmf-mcp-server:$IMAGE_TAG
docker push $DOCKER_REGISTRY/tmf-triaging-agent:$IMAGE_TAG

kubectl -n vibe-agents create secret generic tmf-agent-secrets --from-literal=ANTHROPIC_API_KEY=<key>
export TMF_PUBLIC_AGENT_URL=<url the Adapter/Fabric can reach> TMF_ADAPTER_URL=... \
  TMF_PROXY_REGISTER_URL=... TMF_PROXY_LOOKUP_URL=... TMF_PROXY_AGENTS_URL=... \
  TMF_GATEWAY_INVOKE_URL=... TMF_OBSERVABILITY_API_URL=...
envsubst < ../aks-deployment/tmf-agents.yaml | kubectl apply -f -
```
The MCP server must be Ready first. The agent reaches it at
`tmf-mcp-server.vibe-mcp.svc.cluster.local:8800/mcp`.

The Essedum builder (adk-code-builder-deployer) is not used. It builds from the
zip root, but the agent image needs `A2A-T/` and `shared/` from the `TMF-agents/`
root, so build and push the images as above.

## How to check the agents are up

Run `./verify.sh` from `TMF-agents/` (exit code 0 = all hard checks pass):
```bash
# docker compose
./verify.sh http://localhost:8086 http://localhost:8800
# kubernetes
kubectl -n vibe-mcp    get pods -l app=tmf-mcp-server
kubectl -n vibe-agents get pods -l app=tmf-triaging-agent
kubectl -n vibe-agents port-forward svc/tmf-triaging-agent 8086:8086 &
kubectl -n vibe-mcp    port-forward svc/tmf-mcp-server     8800:8800 &
./verify.sh
```

| Check | Command | Healthy result |
|---|---|---|
| Container health (compose) | `docker compose ps tmf-mcp-server tmf-triaging-agent` | both `healthy` |
| MCP server answers | MCP `initialize` POST to `:8800/mcp` | HTTP 200 |
| Agent process alive | `GET :8086/healthz` | 200 `{"status":"ok"}` |
| Agent can reach MCP | `GET :8086/readyz` | 200, `"mcp":"ok"`, `tool_count` 20 (503 if MCP is unreachable) |
| Agent card | `GET :8086/.well-known/agent.json` | 200, name "Infosys Network Triaging Agent" |
| Registered with Fabric | `GET :8086/status` | `kid` set, `fabric":"ACTIVE"`, `in_sync":true` |
| Logs | `docker compose logs -f tmf-triaging-agent` or `kubectl -n vibe-agents logs deploy/tmf-triaging-agent` | `Registered via Adapter kid=...` |

`/readyz` also shows `anthropic_key_set`. If it is `false`, triage requests will fail
at the LLM step.

If `/status` shows `kid: null`, the Adapter or Fabric is not accepting registration.
The agent retries every `REGISTER_RETRY_INTERVAL_S` seconds (default 60) and
`POST :8086/register` forces an attempt. With `PROXY_*` unset, `proxy_db` shows
`DISABLED` and `in_sync` depends on the Fabric only.

## Local registration without the GCP Adapter (dev only)

`dev-adapter-stub/` is a stand-in for the Adapter/Fabric: no JWS signing, no mTLS, no
real Fabric, in-memory state. It lets you test registration end to end:
```bash
docker build -t essedum/tmf-dev-adapter dev-adapter-stub
docker run -d --name tmf-dev-adapter --network tmf-net -p 8812:8090 essedum/tmf-dev-adapter
# run the agent with -e ADAPTER_URL=http://tmf-dev-adapter:8090
curl localhost:8812/agents      # lists what registered
```
In compose: `docker compose --profile infra --profile tmf-dev up -d tmf-dev-adapter` and
`TMF_ADAPTER_URL=http://tmf-dev-adapter:8090`. For production, use the real Adapter.

## Blockers found and fixed
| Blocker | Fix |
|---|---|
| No Dockerfile for the MCP server or the agent in `TMF-agents/` | Added `mcp_server/Dockerfile`, `new-triaging-agent/Dockerfile` (context `TMF-agents/`, no manual `vendor/` step) |
| MCP server bound to 127.0.0.1 (unreachable from other containers) | `FASTMCP_HOST=0.0.0.0`, `FASTMCP_PORT=8800` in the image |
| `mcp>=1.2.0` now installs mcp 2.x, which removed `FastMCP` (crash at start) | Pinned `mcp>=1.2.0,<2` in both requirements files |
| `pyyaml` missing from the agent requirements (`a2a_telecom` imports it) | Added |
| `card.py` hardcoded `PUBLIC_AGENT_URL` (GCP demo host) and the A2A-T source path | `PUBLIC_AGENT_URL` and `A2AT_PYTHON_PATH` env vars |
| Port default 8076 in code vs 8086 in docs | Default is now 8086 |
| Empty `PROXY_*` env (compose default) made the agent call nonsense URLs | Empty means "no proxy": proxy steps skipped, `/status` shows `DISABLED` |
| Registration was tried once at startup, never retried | Background retry loop (`REGISTER_RETRY_INTERVAL_S`); tested against a mock Adapter that came up late |
| `AGENT_INTERNAL_URL` defaulted to a TMF host (100.88.40.47) | Defaults to `http://127.0.0.1:<port>/a2a` |
| No deep readiness check | Added `GET /readyz` (agent to MCP, tool count) and `verify.sh` |
| Proxy defaults pointed at a TMF-only host (10s timeout per retry); retries logged full HTML pages every 60s | `PROXY_*` default to disabled; errors logged as one short line; retries back off (60s doubling to 600s, `REGISTER_RETRY_MAX_S`) |
| MCP log flooded by `ClosedResourceError` tracebacks on every client disconnect | Filter drops only that record; real errors still log |
| Duplicate `profiles:` keys in `docker-compose.yml` | Removed |
| No public route for the agent | Added `aks-deployment/tmf-agents-ingress.yaml` |
| No compose services or k8s manifests | Added to `docker/docker-compose.yml` and `aks-deployment/tmf-agents.yaml` |

## Still open (needs people or information, not code)
1. **GCP Adapter is down.** `https://adapter-gcp-936770599855.us-central1.run.app/` returns a Google "500 Server Error, try again in 30 seconds" page and `/healthz` returns a Google 404, although `TMF-developer/adapter-gcp` defines `/healthz`. The Cloud Run service is not serving its current revision, so this is not caused by the agent's request body. The Adapter owners must redeploy or fix it (`TMF-developer/adapter-gcp/deploy.sh`). The agent registers on its own once the Adapter is healthy.
2. `PROXY_*`, `GATEWAY_INVOKE_URL`, `OBSERVABILITY_API_URL`: provide this environment's URLs. They are optional. Leaving the `PROXY_*` values empty runs the agent without a proxy.
3. `TMF_PUBLIC_AGENT_URL` and `TMF_AGENT_HOST`: choose the DNS name, create the TLS secret, then apply `tmf-agents-ingress.yaml`.
4. MCP tools return canned scenario data (`shared/data_store.py`). Replace with real OSS/BSS backends before production.
5. `TRIGGER_SUPERVISOR` defaults to false. Set it to true only when `GATEWAY_INVOKE_URL` and `OBSERVABILITY_API_URL` are valid.
