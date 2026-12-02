# Onboarding: Network Triaging Agent and telecom MCP server

Written for: engineers onboarding these services into the Essedum Python backend.

## Summary

Two folders are onboarded into Essedum as Docker services:

| Folder | What it is | Container port | Local port used in testing |
|---|---|---|---|
| `mcp_server/` | FastMCP tool server, 20 telecom tools at `/mcp` | 8800 | 8800 |
| `new-triaging-agent/` | FastAPI A2A-T triaging agent | 8080 | 8086 |

The Essedum Python backend (`agent-designer-backend/`) consumes them:

- **MCP server:** an `mcp_tool` node in a flow with `server_url=http://telecom-mcp:8800/mcp` and a `tool_name`. `POST /api/v1/mcp/test` checks connectivity.
- **Triaging agent:** an `http_request` node calling the agent's HTTP endpoints. The backend has no A2A client.

The Java backend (`sv/`) is not involved.

## Status at a glance

| Item | Status |
|---|---|
| Code and config changes | Done |
| Python syntax check | Passed |
| Compose file YAML parse | Passed (31 services, new services on `backend-net`) |
| Local run: MCP server | Passed: 20 tools listed, `lookupCustomer` returns data |
| Local run: triaging agent | Passed: `/healthz` OK, agent card `url` equals `PUBLIC_AGENT_URL` |
| End-to-end triage run | **Not done**: needs `ANTHROPIC_API_KEY` and the proxy, gateway and observability services |
| Docker image builds and `compose up` | **Not done**: Docker is not installed on this machine |
| `a2a_telecom` vendored into repo | **Not done**: licence decision needed (see Blockers) |
| Committed to git | **Not done**: both folders are untracked |

## Changes made

### `new-triaging-agent/triaging_agent/card.py`
- `PUBLIC_AGENT_URL` is read from the environment and is **required**. The module raises `RuntimeError` at import if it is empty. The hardcoded nip.io address is removed.
- The agent card's `url` uses `PUBLIC_AGENT_URL`. The hardcoded `http://127.0.0.1:8086` is removed.
- The A2A-T package path is read from `A2AT_PYTHON_PATH`, falling back to the original relative location.

### `new-triaging-agent/triaging_agent/agent.py`
- Hardcoded `100.88.40.47` defaults (proxy and internal URLs) changed to `127.0.0.1`.
- `GATEWAY_INVOKE_URL` default changed from `100.88.3.70` to `127.0.0.1:4000`.
- `ADAPTER_URL` still defaults to a Cloud Run URL. Confirm whether that is intended.

### `mcp_server/server.py`
- Hardcoded OpenSearch IP and `admin/admin` credentials removed. `OPENSEARCH_USER` and `OPENSEARCH_PASSWORD` default to empty.
- `OPENSEARCH_URL` defaults to `https://127.0.0.1:9200`. **Placeholder: confirm the real value.**

### `new-triaging-agent/requirements.txt`
- `mcp>=1.2.0` changed to `mcp>=1.2.0,<2`. **Bug fix:** `mcp` 2.x removed `FastMCP` and `streamablehttp_client`, so both services failed to import with a fresh install.

### New files
- `new-triaging-agent/.env.sample`: all variables, no secrets. Copy to `.env` and fill in.
- `new-triaging-agent/Dockerfile`: Python 3.11-slim, runs `uvicorn triaging_agent.agent:app` on port 8080. Expects `vendor/a2a_telecom/`.
- `mcp_server/Dockerfile`: Python 3.11-slim, runs `python -m mcp_server.server` on port 8800. Build context is the repo root, because it copies `new-triaging-agent/shared/`.
- `.dockerignore` at the repo root: keeps the `telecom-mcp` build context small. It does not affect the `triaging-agent` build, which uses its own context.

### `docker/docker-compose.yml`
Two services added before `py-job-executor`, on `backend-net`:
- `telecom-mcp`: context `..`, dockerfile `mcp_server/Dockerfile`, host port `${TELECOM_MCP_PORT:-8800}`.
- `triaging-agent`: context `../new-triaging-agent`, env from `../new-triaging-agent/.env`, sets `PUBLIC_AGENT_URL=http://triaging-agent:8080` and `MCP_SERVER_URL=http://telecom-mcp:8800/mcp`, depends on `telecom-mcp`, host port `${TRIAGING_AGENT_PORT:-8086}`.

### `docker/.env.sample`
Appended a commented section: `TELECOM_MCP_PORT`, `TRIAGING_AGENT_PORT`, `OPENSEARCH_URL`, `OPENSEARCH_USER`, `OPENSEARCH_PASSWORD`.

## Local test results

Run with a Python 3.14 virtual environment in the scratchpad, using `requirements.txt` (with `mcp` 1.30.0) and `protobuf`:

- **Triaging agent** (`uvicorn triaging_agent.agent:app` on port 8086, `A2AT_PYTHON_PATH` pointing at the Downloads copy of `a2a_telecom`):
  - `GET /healthz` returns `{"status":"ok"}`.
  - `GET /.well-known/agent.json` returns `url: http://127.0.0.1:8086`, which matches `PUBLIC_AGENT_URL`.
- **MCP server** (`python -m mcp_server.server` on port 8800):
  - Lists 20 tools: `lookupCustomer`, `getServices`, `getServiceKPIs`, `getServiceNetworkPath`, `scanRegionalKPIs`, `resolveNetworkPath`, `getInterfaceTelemetry`, `getAlarms`, `getUtilisationTrend`, `querySyslog`, `getCMDBChanges`, `getQoSPolicy`, `lookupPlaybook`, `getAlternatePaths`, `getMaintenanceWindows`, `preFlightCheck`, `netconfEditConfig`, `validateServiceKPIs`, `raiseCapacityTicket`, `get_latest_execution_id`.
  - `lookupCustomer("ENT-001")` returns "Contoso Manufacturing Ltd".

Both test processes were stopped after the checks.

## Blockers and decisions

1. **`a2a_telecom` licence (decision needed).** The package is in `Downloads/TMF-developer/TMF-developer/A2A-T/src/python/a2a_telecom`. Its `pyproject.toml` lists the licence as `RAND` and there is no LICENSE file in the folder. Copying it into this repo would redistribute it, so it is **not vendored**. Options:
   - Get written approval to vendor it into `new-triaging-agent/vendor/a2a_telecom/`, then the agent Dockerfile works as written.
   - Publish it to an internal package index and install it with `pip` in the Dockerfile.
   - Keep the package outside the repo and mount it at build time.
2. **Docker is not installed** on this machine, so image builds and `compose up` are unverified.
3. **`new-triaging-agent/.env` does not exist yet.** The compose file reads it, so `docker compose up` fails until it is created from `.env.sample`.
4. **Secret file in the repo.** `new-triaging-agent/.env copy` is untracked, not gitignored, and the same size as `.env`. It likely holds the Anthropic key. It has **not** been deleted. Delete it and rotate the key if it was ever committed.
5. **Open defaults to confirm:** `OPENSEARCH_URL` (placeholder `https://127.0.0.1:9200`) and `ADAPTER_URL` (Cloud Run default).
6. **Location:** keep these folders at the repo root, or move them to a separate repo cloned next to `essedum-platform/`.
7. **Not committed.** Commit on a feature branch when you decide to.

## Steps to finish

1. Decide on the `a2a_telecom` licence (blocker 1). Once decided, place the package at `new-triaging-agent/vendor/a2a_telecom/` or configure the internal index.
2. Delete `new-triaging-agent/.env copy` and rotate the Anthropic key if it was committed.
3. Create `new-triaging-agent/.env` from `new-triaging-agent/.env.sample`. Set at least `ANTHROPIC_API_KEY`, `PUBLIC_AGENT_URL=http://triaging-agent:8080` and `SUPERVISOR_AGENT_NAME`.
4. Install Docker Desktop, then run:
   ```bash
   cd docker
   docker compose config -q
   docker compose up -d --build telecom-mcp triaging-agent
   docker compose logs -f triaging-agent
   ```
5. Check the services:
   - `curl http://localhost:8086/healthz` returns OK.
   - `curl http://localhost:8086/.well-known/agent.json` shows `url` equal to `PUBLIC_AGENT_URL`.
   - From the backend container, `POST http://agent-designer-backend:8180/api/v1/mcp/test` with `{"server_url": "http://telecom-mcp:8800/mcp"}` lists the 20 tools. Confirm the backend's internal port first.
6. Add the services to Essedum: an `mcp_tool` node (`server_url=http://telecom-mcp:8800/mcp`, for example `tool_name=getAlarms`) and an `http_request` node pointed at the agent. Run one end-to-end triage with a real key and the proxy, gateway and observability services reachable.
7. Set `OPENSEARCH_URL` and `ADAPTER_URL` to real values.
8. Commit on a feature branch and open a PR against `main`.
