# Onboarding the Network Triaging Agent and MCP Server into Essedum

## Overview

Two components are onboarded, from the `TMF-agents/` folder at the repo root:

| Component | Path (in `TMF-agents/`) | Role | Port |
|---|---|---|---|
| MCP tool server | `mcp_server/` | FastMCP server exposing the telecom tools (`getAlarms`, `querySyslog`, `lookupPlaybook`, `netconfEditConfig`, ...) | 8800 (`/mcp`) |
| Network Triaging Agent | `new-triaging-agent/` | FastAPI A2A-T agent. Calls the MCP server and Anthropic. Registers itself via the Adapter, Agent Fabric and the Essedum proxy. | 8086 |

Supporting folders kept because the two components need them:

- `shared/`: used by the MCP server (`from shared import data_store`).
- `A2A-T/src/python/`: the `a2a_telecom` and `a2a_fabric` source. The agent needs it at import time.

Everything else from the original TMF bundle (RCA and remediation agents, transport agent, scripts, logs, backups) has been removed from `TMF-agents/`.

## Onboarding status

**Status: NOT ONBOARDED.** Both components run locally. Registration with the Adapter fails, so the agent is not visible to Agent Fabric or the Essedum proxy and the platform cannot route tasks to it.

| Check | Result |
|---|---|
| MCP server starts and answers `initialize` at `http://127.0.0.1:8800/mcp` | **Yes (HTTP 200)** |
| Triaging agent imports and starts on port 8086 | **Yes** |
| `GET /healthz` | **200** |
| `GET /.well-known/agent.json` | **200** |
| Registration with the Adapter (`POST /register`) | **Fails: HTTP 502.** The Adapter at `https://adapter-gcp-936770599855.us-central1.run.app` returned `500 Server Error` ("Please try again in 30 seconds"). |
| Registration with the Essedum proxy | **Not reached.** It runs only after the Adapter succeeds. |
| Agent visible in the proxy's agent list | **No** |
| End-to-end triage request through the gateway | **Not tested** |
| Docker images | **Not built or tested** |
| Docker Compose services and Nginx routes | **Not added** |

### Why it is still not onboarded

1. **Registration is the blocker.** Onboarding means the Adapter accepts the agent card, Fabric issues a kid, and the proxy records the agent. The agent has not got past the first step.
2. **The Adapter returns HTTP 500.** The Adapter is a remote GCP service. The registration body (about 1.8 KB) is accepted by our code and sent, but the Adapter fails. The response does not say whether the cause is an outage or the body itself.
3. **The Adapter URL is a default, not a confirmed setting.** `ADAPTER_URL` falls back to the GCP address in `triaging_agent/agent.py`. No environment file confirms it.
4. **Environment configuration is incomplete.** No `.env` exists for this deployment, so the agent runs on defaults. The proxy, gateway and observability URLs are unknown.
5. **Deployment work is not done.** `docker/docker-compose.yml` has no `mcp-server` or `triaging-agent` service and there are no Nginx routes.

### Blockers, as of the latest check

| Blocker | Status |
|---|---|
| Deployment source decided | **Resolved.** `TMF-agents/` is the source. |
| Adapter returns HTTP 500 (root path and `POST /register`) | **Open.** Checked again: the root URL still returns 500. Owned by the Adapter / Agent Fabric team. |
| Environment URLs (proxy, gateway, observability, Adapter) for this deployment | **Open.** Only TMF defaults are known. |
| Compose services and Nginx routes | **Open.** Not written yet. |

### What is needed to finish onboarding

- Confirm with the Adapter and Agent Fabric owners that their service is healthy and that they accept this agent's registration body.
- Provide the Adapter, proxy, gateway and observability URLs for this environment, so an env file can be written.
- Re-run `POST /register` and confirm the proxy records the agent.
- Run one end-to-end triage request through the gateway.
- Add the Compose services and Nginx routes.

## Prerequisites

- Python 3.11 or later. The Dockerfiles use 3.11. The local test used 3.10.
- Dependencies from `TMF-agents/requirements.txt` (the MCP server and agent share it).
- An Anthropic API key.
- URLs for the Adapter, the Essedum proxy, the gateway and the observability API.

## Steps

### 1. Check the A2A-T source

The agent imports `a2a_telecom` from `TMF-agents/A2A-T/src/python`. `card.py` computes that path from its own location, and this version ignores the `A2AT_PYTHON_PATH` environment variable.

Confirm the folder exists:

```bash
ls TMF-agents/A2A-T/src/python/a2a_telecom/__init__.py
```

If it is missing, copy it from the A2A-T source:

```bash
mkdir -p TMF-agents/A2A-T/src
cp -r TMF-developer/A2A-T/src/python TMF-agents/A2A-T/src/
```

Note: the essedum-root folder `A2A-T/src/python/a2a_telecom` holds only `__pycache__` and no source. Do not use it.

### 2. Install dependencies and set configuration

```bash
cd TMF-agents
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Set these environment variables (or create an env file, which is not in the repo):

| Variable | Notes |
|---|---|
| `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL` | LLM access. Required. |
| `PUBLIC_AGENT_URL` | **Required.** Address other services use to reach the agent. `http://127.0.0.1:8086` locally. The agent refuses to start without it. |
| `AGENT_PORT` | Default 8086 |
| `MCP_SERVER_URL` | Default `http://127.0.0.1:8800/mcp` |
| `TRIAGING_AGENT_URL`, `RCA_AGENT_URL`, `REMEDIATION_AGENT_URL` | Used only by `run_demo.py`, which has been removed. Not needed for the onboarded pair. |
| `ADAPTER_URL`, `PROXY_REGISTER_URL`, `PROXY_LOOKUP_URL`, `PROXY_AGENTS_URL` | Registration endpoints. Defaults are the GCP Adapter and an internal proxy address. Confirm them for this environment. |
| `AGENT_INTERNAL_URL`, `GATEWAY_INVOKE_URL`, `OBSERVABILITY_API_URL`, `SUPERVISOR_AGENT_NAME` | Other services. Confirm for this environment. |

Do not commit secrets. The `.env.example` in `TMF-agents/` has placeholders only.

### 3. Start the MCP tool server (first)

From `TMF-agents/`:

```bash
python -m mcp_server.server
```

It serves `http://127.0.0.1:8800/mcp`. Check it with an MCP `initialize` request. It should return HTTP 200.

### 4. Start the triaging agent

From `TMF-agents/new-triaging-agent/`:

```bash
PYTHONPATH=. PUBLIC_AGENT_URL=http://127.0.0.1:8086 AGENT_PORT=8086 \
  uvicorn triaging_agent.agent:app --host 127.0.0.1 --port 8086
```

Check:

```bash
curl http://127.0.0.1:8086/healthz                 # 200
curl http://127.0.0.1:8086/.well-known/agent.json  # 200, agent card
```

### 5. Register

- Registration is attempted at startup. If the Adapter is unreachable, the server still starts. Retry manually with `curl -X POST http://127.0.0.1:8086/register`.
- The current result is HTTP 502 (the Adapter returns 500). See "Why it is still not onboarded".
- Remove the agent with `POST /deregister`.
- The registration body comes from `build_registration_payload()` in `triaging_agent/card.py`. Do not change it without coordinating with the Adapter and Agent Fabric teams.

### 6. Verify (after registration succeeds)

- `GET /status` reports the kid, agent ID and Fabric sync state.
- The agent appears in the proxy's agent list (`PROXY_AGENTS_URL`).
- Send a test A2A-T request through the gateway. MCP tool calls should appear in the MCP server output.

### 7. Docker Compose and Nginx (not done)

- Add a `mcp-server` service and a `triaging-agent` service to `docker/docker-compose.yml`, with the environment from step 2, on the same network as the proxy and Adapter.
- Add Nginx routes only if the UI must reach the agent.
- Docker build context for the agent is `TMF-agents/new-triaging-agent/`. It needs `A2A-T` copied into `vendor/`, as its Dockerfile expects. Confirm this before building.

## Known gaps

- **Blocker:** registration with the Adapter returns HTTP 502 (the Adapter returns 500). See "Why it is still not onboarded".
- The `triaging_agent/openapi-agent.yaml` file in `TMF-agents/new-triaging-agent/` is the generic "A2A-T Demo Agent" template (port 9001). It must be updated to the real endpoints.
- `TMF-agents/README.md` describes the original three-agent setup. Parts of it no longer apply.
- A stray `triaging_agent/` folder sits at the top level of `TMF-agents/`. The agent uses `new-triaging-agent/triaging_agent/`. Remove the stray copy after confirming it is not used.
- The MCP tools appear to return simulated data (CMDB, KPIs, NETCONF). Confirm real backends before production.
- The root-level `mcp_server/` and `new-triaging-agent/` folders in the essedum repo are the earlier onboarding. They differ from `TMF-agents/`. **Decision:** `TMF-agents/` is the deployment source. The root-level copies are superseded and should be removed or kept only as reference.
