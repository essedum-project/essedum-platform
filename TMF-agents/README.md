# Contoso BIP-VIDEO-001 Backbone Congestion - 3 Agents + MCP Server

Reference implementation of the HVS2 5-agent flow, focused on the three
Infosys-side agents:

| Agent                        | Role         | Port | Notes |
|------------------------------|--------------|------|-------|
| Network Triaging Agent       | Supervisor   | 8801 | **A2A-T compatible** (Task-T NL profile) |
| RCA Agent                    | Sub-agent    | 8802 | Multi-source evidence fusion |
| Remediation Agent            | Sub-agent    | 8803 | NETCONF RSVP-TE reroute + KPI gate |
| MCP Server                   | Tool surface | 8800 | 19 OSS/BSS/telemetry/remediation tools |

The MCP server hosts every tool the document calls out (`resolveNetworkPath`,
`getInterfaceTelemetry`, `getAlarms`, `getUtilisationTrend`, `querySyslog`,
`getCMDBChanges`, `getQoSPolicy`, `lookupPlaybook`, `getAlternatePaths`,
`getMaintenanceWindows`, `preFlightCheck`, `netconfEditConfig`,
`validateServiceKPIs`, plus the Phase A/B BSS/CRM helpers). All tools return
the canned values from the scenario.

Each agent reasons with **Anthropic Claude** in a ReAct loop, calling MCP
tools as needed. The Triaging Agent calls the RCA and Remediation agents
over HTTP, mirroring the supervisor pattern from the doc.

---

## Setup

```powershell
# from TMF/Agents/
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip `
  --trusted-host infyartifactory.jfrog.io `
  --index-url https://username:token@infyartifactory.jfrog.io/artifactory/api/pypi/pypi-virtual/simple

# distro & httpx ship pre-built scripts in their wheels that trip pip's
# strict path-validation check on this Windows venv. Build them from sdist
# first (their entry_points launchers get generated cleanly):
.\.venv\Scripts\python.exe -m pip install --no-cache-dir --no-binary distro,httpx distro httpx `
  --trusted-host infyartifactory.jfrog.io `
  --index-url https://username:token@infyartifactory.jfrog.io/artifactory/api/pypi/pypi-virtual/simple

# Then the rest of requirements.txt
.\.venv\Scripts\python.exe -m pip install -r requirements.txt `
  --trusted-host infyartifactory.jfrog.io `
  --index-url https://username:token@infyartifactory.jfrog.io/artifactory/api/pypi/pypi-virtual/simple

# Copy the env template and add your key
copy .env.example .env
notepad .env   # set ANTHROPIC_API_KEY

# Pull env vars into the current shell (one-liner)
Get-Content .env | ForEach-Object {
  if ($_ -match '^([^#=]+)=(.*)$') { Set-Item -Path env:$($matches[1].Trim()) -Value $matches[2].Trim() }
}
```

The A2A-T python package ships with this repo at `TMF/A2A-T/src/python` and
is imported via `sys.path` insertion in the agents - no separate install
needed.

## Run

### Windows

```powershell
# Start MCP server + 3 agents in four windows
.\start_services.ps1

# Drive the demo (simulates the Infovista A2A-T request)
python run_demo.py
```

Each agent window prints its own ReAct trace: every Claude text block,
every MCP tool call with arguments, and every tool result preview.

### Ubuntu / Linux server

```bash
# First-time setup. Use --infosys to pull from the corporate Artifactory.
chmod +x init_venv.sh start_services.sh stop_services.sh
./init_venv.sh                 # or:  ./init_venv.sh --infosys
# edit .env to add your ANTHROPIC_API_KEY

./start_services.sh            # launches all 4 services as background nohup processes
.venv/bin/python run_demo.py

tail -f logs/triaging_agent.log    # follow any agent's ReAct trace
./stop_services.sh             # graceful SIGTERM, then SIGKILL after 5s
```

All four services log to `logs/<name>.log` with PIDs in `logs/<name>.pid`.
The start script waits for each port to open before reporting status, so
`run_demo.py` can be invoked immediately after it returns.

## Flow

```
Infovista (simulated by run_demo.py)
   |   A2A-T  InvestigateServiceDegradation  (Task-T NL)
   v
Network Triaging Agent  ============================== :8801
   - resolveNetworkPath
   - getInterfaceTelemetry
   - getAlarms
   |
   |  HTTP   /rca/analyse
   v
RCA Agent  ============================================ :8802
   - getUtilisationTrend
   - querySyslog
   - getCMDBChanges
   - getQoSPolicy
   - lookupPlaybook
   - getAlternatePaths
   |
   |  returns rootCauseCode + playbook + altPath + risk
   v
Network Triaging Agent (supervisor decision gate)
   |
   |  HTTP   /remediate/execute
   v
Remediation Agent  ==================================== :8803
   - getMaintenanceWindows
   - preFlightCheck
   - netconfEditConfig
   - validateServiceKPIs
   - raiseCapacityTicket
   |
   v
Network Triaging Agent -> A2A-T response back to caller
```

## Files

```
Agents/
  requirements.txt
  .env.example
  start_services.ps1
  run_demo.py                       # Infovista-side driver
  README.md

  shared/
    data_store.py                   # canned data (alarms, KPIs, telemetry, ...)
    mcp_client.py                   # streamable-HTTP MCP helper
    llm_runner.py                   # Anthropic ReAct loop w/ MCP tool dispatch

  mcp_server/
    server.py                       # FastMCP HTTP server (port 8800)

  triaging_agent/
    card.py                         # A2A-T Agent Card (Task-T NL)
    agent.py                        # FastAPI service (port 8801)

  rca_agent/
    agent.py                        # FastAPI service (port 8802)

  remediation_agent/
    agent.py                        # FastAPI service (port 8803)
```

## A2A-T compatibility

The Triaging Agent's HTTP surface is the A2A-T touchpoint:

| Endpoint                       | Description |
|--------------------------------|-------------|
| `GET  /.well-known/agent.json` | A2A Agent Card with `capabilities.extensions[]` declaring `task-t/nl/v1` and `metadata.telecomAgentProfile` (domains: IP, TRANSPORT; layer: NETWORK; pattern: HIERARCHICAL). |
| `POST /a2a/message`            | Accepts an A2A `messages.send` body with a Task-T metadata block. The agent deserialises via `a2a_telecom.task_t.deserialize_telecom_task`, validates with `validate_telecom_task`, and replies with a Task-T-tagged response part. |
| `GET  /healthz`                | Liveness probe. |
| `POST /orchestrate`            | Plain-JSON convenience endpoint that skips the A2A envelope. |

`run_demo.py` constructs the request via the same A2A-T python helpers used in
`TMF/A2A-T/examples`, so the on-the-wire payload is identical to what
Infovista would send.
