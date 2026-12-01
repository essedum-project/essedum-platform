# Swap dummy supervisor for real Network Triaging Agent in proxy_flow

## Context

The proxy_flow stack (A2A-T + adapter-gcp + agent_proxy + auth_service) currently
talks to a **dummy supervisor agent** at `proxy_flow/agent.py` that emits canned
HVS2 fixtures over SSE. A real Network Triaging Agent was built at
`Agents/triaging_agent/agent.py` that drives an MCP server + RCA Agent + Remediation
Agent over a Claude ReAct loop.

The goal is to make the **real** Network Triaging Agent the supervisor in
proxy_flow **without changing any other service** — adapter-gcp, agent_proxy,
auth_service, and the A2A-T extension package stay byte-for-byte the same.
The Adapter and the UI rely on a fixed wire contract (SSE event format, agent
card shape, `/register` / `/deregister` / `/status` payloads), so the
Network Triaging Agent has to expose that surface and emit the same
`TaskStatusUpdateEvent` frames.

User decisions captured in clarifying questions:
- **Code location:** extend `Agents/triaging_agent/agent.py` (one supervisor
  process, listens on port 8086 — same as the dummy).
- **Schema mapping:** real-agent data only; if a field the dummy used to emit
  is not in the real agent's output, omit it (don't fall back to a fixture).

---

## What the dummy exposes (the contract to match)

Source: `proxy_flow/agent.py:1-843`.

### Endpoints (port 8086, plain HTTP)

| Path | Method | Body | Response |
|---|---|---|---|
| `/register` | POST | `{}` | `{ "status": "registered" \| "already_registered", "kid": "...", "agent_id": "..." }`. Internally calls Adapter `POST /agents` with the **agent card payload** at `proxy_flow/agent.py:107-182`, then `register_with_proxy(kid, agent_id)` to `PROXY_REGISTER_URL`. Idempotent — checks Fabric status first. |
| `/deregister` | POST | `{}` | `{ "status": "deregistered", "kid": "...", "agent_id": "...", "fabric": <body> }`. Calls Adapter `DELETE /agents/{agent_id}` and `DELETE PROXY_AGENTS_URL/{kid}`. |
| `/status` | GET | — | `{ kid, agent_id, internal_url, proxy_db, fabric, in_sync, proxy_kid, proxy_agent_id }`. See `_build_status_report` at `proxy_flow/agent.py:440-478`. |
| `/a2a` | POST | A2A `messages/send` envelope — body is either `{ "message": { ... } }` or `{ "params": { "message": { ... } } }` | **SSE stream** of `TaskStatusUpdateEvent` frames. Headers `Content-Type: text/event-stream`, `Cache-Control: no-cache`, `Connection: close`, `X-Accel-Buffering: no`. |
| `/openapi.yaml` | GET | — | Serves `proxy_flow/openapi-agent.yaml`. |

### SSE wire format — exact byte shape

Helper `_send_sse` at `proxy_flow/agent.py:415-421`:

```
event: status-update\ndata: <minified JSON>\n\n
```

Frame builder `_build_status_update` at `proxy_flow/agent.py:83-100`:

```json
{
  "task_id": "task-<8hex>",
  "context_id": "ctx-<8hex>",
  "status": {
    "state": "TASK_STATE_*",
    "timestamp": "2026-05-06T09:00:00Z",
    "message": {
      "message_id": "msg-<8hex>",
      "role": "ROLE_AGENT",
      "task_id": "...",
      "context_id": "...",
      "parts": [{ "text": "<phase text>" }]
    }
  },
  "metadata": { ... }
}
```

Phase sequence (one SSE frame per phase, on a single open TCP connection):

| # | state | metadata |
|---|---|---|
| 1 | `TASK_STATE_SUBMITTED` | `{ "in_reply_to": <inbound messageId> }` |
| 2 | `TASK_STATE_WORKING` | `{ "phase": "C_NETWORK_TRIAGING", "phaseStatus": "COMPLETED", "nextPhase": "D_RCA", "triageEvidence": {...} }` |
| 3 | `TASK_STATE_WORKING` | `{ "phase": "D_RCA", "phaseStatus": "COMPLETED", "nextPhase": "D_REMEDIATION", "rcaResult": {...} }` |
| 4 | `TASK_STATE_WORKING` | `{ "phase": "D_REMEDIATION", "phaseStatus": "EXECUTED", "nextPhase": "E_KPI_VALIDATION", "remediationResult": {...} }` |
| 5 | `TASK_STATE_COMPLETED` | `{ "phase": "E_CLOSURE", "phaseStatus": "COMPLETED", "correlationId": "...", "resolution": {...}, "evidence": {...} }` |

Detail per phase in `proxy_flow/agent.py:615-754`. The `evidence.summary` /
`text_parts` / `data_parts` / `raw_parts` / `url_parts` counts in the COMPLETED
frame come from inspecting the inbound `parts[]`.

`task_id` / `context_id` allocation at `proxy_flow/agent.py:603-605`:
```python
task_id    = f"task-{uuid.uuid4().hex[:8]}"
context_id = msg.get("context_id") or msg.get("contextId") or f"ctx-{uuid.uuid4().hex[:8]}"
```

### Agent card (sent during registration)

Full structure at `proxy_flow/agent.py:107-182`. Key fields:
- `name`: "Infosys Network Triaging Agent"
- `version`: "1.0.0"
- `provider.organization`: "infosys"
- `skills[]` with ids `ip-network-triage`, `rca-remediation`
- `capabilities.streaming: true`, `push_notifications: false`
- `default_input_modes: ["application/json", "text/plain"]`
- `default_output_modes: ["application/json", "text/event-stream"]`
- `fabric_profile.agentKind`, `operationalState`, `functionalScenario`, `deployment`

### Bootstrap registration

`bootstrap_registration()` at `proxy_flow/agent.py:760-825` — runs once at startup.
Reconciles proxy DB ↔ Fabric ↔ in-memory state with self-healing rules.

### Environment variables

```
AGENT_PORT             8086 (default)
ADAPTER_URL            https://adapter-gcp-936770599855.us-central1.run.app
AGENT_INTERNAL_URL     http://100.88.40.49:8086/a2a
PROXY_REGISTER_URL     http://100.88.40.47:8082/agents/register
PROXY_LOOKUP_URL       http://100.88.40.47:8082/agents/by-url
PROXY_AGENTS_URL       http://100.88.40.47:8082/agents
```

---

## Changes — what gets touched, what doesn't

### Files MODIFIED

1. **`Agents/triaging_agent/agent.py`** — the only behavioural change in this plan.
2. **`Agents/triaging_agent/card.py`** — replace the minimal A2A-T card with the
   full agent card / fabric_profile body the dummy registers (so the Adapter
   sees the same registration payload).
3. **`Agents/triaging_agent/__init__.py`** — no change.
4. **`Agents/start_services.sh`** / **`Agents/start_services.ps1`** — set
   `AGENT_PORT=8086` so the triaging window listens where the proxy expects.
5. **`Agents/.env.example`** — add the 6 env vars used by the proxy_flow
   integration (`ADAPTER_URL`, `AGENT_INTERNAL_URL`, `PROXY_REGISTER_URL`,
   `PROXY_LOOKUP_URL`, `PROXY_AGENTS_URL`, `AGENT_PORT`).
6. **`Agents/run_demo.py`** — update default `TRIAGING_AGENT_URL` to port
   `8086` so the standalone demo still hits the right port.

### Files NOT touched

- `proxy_flow/agent.py` — left as reference; just stop running it. The new
  supervisor lives in `Agents/triaging_agent/`.
- `adapter-gcp/**`, `agent_proxy/**`, `auth_service/**` — no changes.
- `A2A-T/**` — no changes.
- `Agents/rca_agent/agent.py`, `Agents/remediation_agent/agent.py` — no changes.
  The supervisor still calls them over HTTP at the same paths.
- `Agents/mcp_server/server.py` — no changes.

---

## Detailed design — `Agents/triaging_agent/agent.py`

The current file has `app: FastAPI` with these routes:
- `GET /.well-known/agent.json`, `GET /healthz`, `POST /a2a/message`, `POST /orchestrate`.

Add these routes (matching the dummy's surface):
- `POST /register`, `POST /deregister`, `GET /status`, `POST /a2a` (SSE), `GET /openapi.yaml`.

Add module-level globals & helpers ported from `proxy_flow/agent.py`:

| New helper | Origin in dummy | Purpose |
|---|---|---|
| `_now_iso()` | `proxy_flow/agent.py:78-80` | ISO-8601 UTC `Z`-suffix timestamp |
| `_build_status_update(...)` | `proxy_flow/agent.py:83-100` | Compose canonical TaskStatusUpdateEvent |
| `register_with_adapter()` | `proxy_flow/agent.py:107-204` | POST agent card to Adapter, return kid+agent_id |
| `register_with_proxy(kid, agent_id)` | `proxy_flow/agent.py:205-232` | POST to `PROXY_REGISTER_URL` |
| `deregister_with_adapter(agent_id)` | (similar in dummy) | DELETE to Adapter |
| `deregister_with_proxy(kid)` | (similar in dummy) | DELETE to proxy |
| `check_fabric_status(agent_id)` | `proxy_flow/agent.py:~280-311` | GET Fabric state via Adapter |
| `_build_status_report()` | `proxy_flow/agent.py:440-478` | Compose `/status` JSON |
| `bootstrap_registration()` | `proxy_flow/agent.py:760-825` | Self-heal at startup |
| Module globals `MY_KID`, `MY_AGENT_ID` | `proxy_flow/agent.py:74-75` | In-memory registration state |
| Env-var constants | `proxy_flow/agent.py:43-72` | `ADAPTER_URL`, `AGENT_INTERNAL_URL`, `PROXY_*` |

These helpers can be lifted **as-is** (synchronous `urllib.request`) and called
from FastAPI handlers via `asyncio.to_thread(...)` so blocking I/O doesn't
stall the event loop. Reusing the dummy's helpers verbatim is the only way
to guarantee identical wire output to the Adapter/proxy.

### The new `/a2a` SSE handler — orchestration loop

```python
@app.post("/a2a")
async def a2a(request: Request) -> StreamingResponse:
    body = await request.json()
    msg = body.get("message") or body.get("params", {}).get("message", {})
    parts = msg.get("parts", [])
    # parse text/data/raw/url parts and Task-T metadata into attrs / env_ctx
    # (mirror proxy_flow/agent.py:542-601)

    task_id    = f"task-{uuid.uuid4().hex[:8]}"
    context_id = msg.get("context_id") or msg.get("contextId") or f"ctx-{uuid.uuid4().hex[:8]}"

    async def event_stream():
        # Frame 1: SUBMITTED
        yield _sse("status-update", _build_status_update(
            task_id, context_id, "TASK_STATE_SUBMITTED",
            text="Task acknowledged",
            metadata={"in_reply_to": msg.get("messageId", "")}))

        # Frame 2: Phase C — real MCP triage
        triage_evidence = await _phase_c_triage(attrs, env_ctx)
        yield _sse("status-update", _build_status_update(
            task_id, context_id, "TASK_STATE_WORKING",
            text=_phase_c_narration(triage_evidence),
            metadata={"phase": "C_NETWORK_TRIAGING",
                      "phaseStatus": "COMPLETED",
                      "nextPhase": "D_RCA",
                      "triageEvidence": triage_evidence}))

        # Frame 3: Phase D RCA — call rca_agent over HTTP
        rca_result = await _phase_d_rca(triage_evidence)
        yield _sse("status-update", _build_status_update(
            task_id, context_id, "TASK_STATE_WORKING",
            text=_phase_d_rca_narration(rca_result),
            metadata={"phase": "D_RCA",
                      "phaseStatus": "COMPLETED",
                      "nextPhase": "D_REMEDIATION",
                      "rcaResult": rca_result}))

        # Frame 4: Phase D Remediation — call remediation_agent over HTTP
        remed_result = await _phase_d_remediation(rca_result)
        yield _sse("status-update", _build_status_update(
            task_id, context_id, "TASK_STATE_WORKING",
            text=_phase_d_remed_narration(remed_result),
            metadata={"phase": "D_REMEDIATION",
                      "phaseStatus": "EXECUTED",
                      "nextPhase": "E_KPI_VALIDATION",
                      "remediationResult": remed_result}))

        # Frame 5: Phase E — terminal
        yield _sse("status-update", _build_status_update(
            task_id, context_id, "TASK_STATE_COMPLETED",
            text=_phase_e_narration(remed_result),
            metadata={"phase": "E_CLOSURE",
                      "phaseStatus": "COMPLETED",
                      "correlationId": env_ctx.get("correlationId"),
                      "resolution": _build_resolution(remed_result),
                      "evidence": _build_parts_inventory(parts)}))

    return StreamingResponse(event_stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "Connection": "close",
                                      "X-Accel-Buffering": "no"})
```

Where the `_phase_*` helpers refactor the existing `triage_and_orchestrate`
body into three async pieces:

| Phase helper | Source | What it does |
|---|---|---|
| `_phase_c_triage(attrs, env_ctx)` | First half of `triage_and_orchestrate` at `Agents/triaging_agent/agent.py:91-124` | Open MCP session, run `run_react_loop` with the triage `only_tools` set, return a dict shaped like `triageEvidence` |
| `_phase_d_rca(triage_evidence)` | Lines 126-148 | POST to `RCA_URL/rca/analyse`, return the rca_agent's JSON response (already includes `rootCauseCode`, `recommendedPlaybook`, `alternatePath`, etc.) |
| `_phase_d_remediation(rca_result)` | Lines 159-177 | POST to `REMEDIATION_URL/remediate/execute`, return the remediation_agent's JSON (already includes `kpiRecovery`, `changeId`, `tunnel`, etc.) |

### Schema mapping (real data only — omit missing fields per user direction)

The dummy projects an HVS2 fixture onto the metadata; the real path projects
real-agent output. Mapping table:

| Dummy fixture key (proxy_flow) | Real source | Action |
|---|---|---|
| `triageEvidence.congestedTrunk` | `getInterfaceTelemetry` result + MCP `resolveNetworkPath` | Real value |
| `triageEvidence.txUtilisationPct`, `efQueueDepthMs`, `outputDropsPps`, `mplsTeBwUtilisationPct` | gNMI telemetry tool result | Real value |
| `triageEvidence.alarms` | `getAlarms` tool result | Real list of alarm IDs (whatever the tool returned) |
| `triageEvidence.faultHypothesis`, `confidence`, `topologyPath` | LLM REASON output / `resolveNetworkPath` | **Omit if not present** — don't fabricate |
| `rcaResult.rootCauseCode`, `causalChain`, `remediationPlan` | rca_agent JSON | Real values; `causalChain` omitted if rca_agent didn't return one |
| `remediationResult.operationId`, `previousPath`, `newPath`, `trk07TxBeforePct`, `trk07TxAfterPct` | remediation_agent JSON | Real values (these match the existing fields `changeId`, `tunnel`, `trk07TxAfterPct`, etc. — just rename in the projector) |
| `resolution.kpiRecovery` | remediation_agent JSON `kpiRecovery` | Real values |
| `resolution.openAction.id` (capacity ticket) | remediation_agent JSON `capacityTicket` | Real value |

A single helper `_project_to_dummy_schema(real_result, slot)` in
`Agents/triaging_agent/projection.py` (new file) does the field renaming so
the projection logic is testable separately from the SSE wiring.

### Startup

`agent.py:main()` becomes:

```python
def main() -> None:
    import uvicorn
    port = int(os.environ.get("AGENT_PORT", "8086"))
    try:
        bootstrap_registration()
    except Exception as exc:
        print(f"[triaging_agent] bootstrap_registration FAILED: {exc}", flush=True)
    uvicorn.run(app, host="0.0.0.0", port=port)
```

Failure of bootstrap is **non-fatal** (same policy as the dummy at line 776),
so the operator can still hit `POST /register` after a network blip.

### Backward compatibility for the standalone demo

Keep `POST /a2a/message`, `POST /orchestrate`, `GET /healthz`, and
`GET /.well-known/agent.json` exactly as they are today. `run_demo.py` keeps
working; only its default `TRIAGING_AGENT_URL` env-var falls back to
`http://127.0.0.1:8086` instead of `8801`.

---

## Critical files (paths)

**Read for context — do not edit:**
- `proxy_flow/agent.py` — full reference (helpers, SSE format, agent card, bootstrap)
- `Agents/rca_agent/agent.py` — knows the JSON shape `_phase_d_rca` will see back
- `Agents/remediation_agent/agent.py` — knows the JSON shape `_phase_d_remediation` will see back
- `Agents/shared/llm_runner.py` — `run_react_loop` signature used in `_phase_c_triage`

**Edit:**
- `Agents/triaging_agent/agent.py` — add `/a2a` SSE, `/register`, `/deregister`, `/status`, `/openapi.yaml`; split orchestration into three phase helpers; add `bootstrap_registration()` call in `main()`
- `Agents/triaging_agent/card.py` — replace `build_triaging_agent_card()` with a builder that produces the full `agent_card` + `fabric_profile` payload the dummy registers (so the Adapter sees identical bytes)
- `Agents/triaging_agent/projection.py` (new) — pure-function field renamers from real-agent JSON → SSE metadata schema
- `Agents/triaging_agent/openapi-agent.yaml` (new — copy from `proxy_flow/openapi-agent.yaml`)
- `Agents/.env.example` — add the 6 proxy_flow env vars
- `Agents/start_services.sh`, `Agents/start_services.ps1` — set `AGENT_PORT=8086` when launching `triaging_agent.agent`
- `Agents/run_demo.py` — change default `TRIAGING_AGENT_URL` to `http://127.0.0.1:8086`

---

## Verification

End-to-end demo flow (run on the Ubuntu server, where adapter-gcp /
agent_proxy / auth_service / MCP / RCA / Remediation are deployed):

1. **Bring up the supervisor on 8086**
   ```bash
   cd Agents
   AGENT_PORT=8086 ./start_services.sh
   curl -fsS http://127.0.0.1:8086/healthz
   curl -fsS http://127.0.0.1:8086/status | jq .
   curl -fsS -X POST http://127.0.0.1:8086/register | jq .   # expect status=registered, kid=..., agent_id=...
   ```

2. **Verify card identity (Adapter saw same bytes the dummy used to send)**
   ```bash
   curl -fsS http://127.0.0.1:8086/.well-known/agent.json | jq '.name, .skills, .capabilities'
   # name must be "Infosys Network Triaging Agent" — exact same string
   ```

3. **Direct SSE test against `/a2a`**
   ```bash
   curl -N -X POST http://127.0.0.1:8086/a2a \
     -H 'Content-Type: application/json' \
     -d @proxy_flow/test_a2a_request.json
   # Should print 5 `event: status-update` frames in order:
   # SUBMITTED -> WORKING (C) -> WORKING (D-RCA) -> WORKING (D-Remediation) -> COMPLETED
   ```

   Compare metadata keys against the dummy's output (saved from a known-good
   run) using `jq -r '.metadata.phase'` on each frame. Phases and ordering
   must match exactly.

4. **Full proxy_flow path (Infovista -> Agent Fabric stub -> Adapter -> AWS LB -> agent_proxy -> Network Triaging Agent)**

   Use the existing Postman / curl recipe that today drives the dummy
   (sends `message/send` JSON-RPC to the GCP Adapter via Fabric stub) — no
   change to that request. Observe the SSE responses streaming back through
   the chain. Expect the same 5 phases, same metadata keys.

5. **Sub-agent linkage**

   Tail `Agents/logs/rca_agent.log` and `Agents/logs/remediation_agent.log`
   on the server during a run. There must be a `POST /rca/analyse` and a
   `POST /remediate/execute` log line per task — confirming the supervisor
   is no longer using the dummy stubs.

6. **Regression for standalone demo**
   ```bash
   .venv/bin/python run_demo.py
   ```
   Still works on its own, hitting `http://127.0.0.1:8086/a2a/message` (the
   A2A-T NL endpoint that already existed). Output is the same single-shot
   JSON response, not SSE — confirms backward compatibility of the existing
   endpoints.

7. **Bootstrap reconciliation**

   Kill the supervisor and restart. `bootstrap_registration()` should
   detect the proxy_db ACTIVE row and reuse the kid (no re-register on the
   Adapter). Verify with `curl /status` — `in_sync: true`.
