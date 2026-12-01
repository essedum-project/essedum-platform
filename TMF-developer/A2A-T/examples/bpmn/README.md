# compile_structured_prompt — BPMN example

A self-contained BPMN example contributed to A2A-T, showing how a single process can serve as the **Prompt Compilation + Token Authority** layer between an orchestrator and downstream agents:

- **in:** a `CompilationRequest` naming a template + routing fields + `inputData` business objects
- **out:** a fully resolved `StructuredPrompt` + a one-time token

The workflow is driven by REST. Everything it needs at runtime (agent registry, prompt-template registry, variable mappings) is baked into BPMN `Parameters` as inline JSON — no external services to spin up.

> Placement assumed: `A2A-T/examples/bpmn/compile-structured-prompt/`. All relative links in this README and the Postman collection use `../../../` to reach A2A-T root from that depth.

## Files in this folder

| File | Purpose |
|---|---|
| `compile_structured_prompt.bpmn` | The workflow. Runs on any BPMN 2.0 engine with code-task support (this example was built on a .NET runtime that compiles inline C# expressions). |
| `compile_structured_prompt.postman_collection.json` | Four runnable requests + one saved example response each, covering NL and HYBRID interaction modes across both branches. |
| `README.md` | This file. |

---

## 1. Scenario

Alarm `ALM-2026-0406-0042` (Base Station Signal Loss, severity=critical) arrives for resource `BTS-KV-0447`. The orchestrator pulls the incident + enrichment context, then one XOR gateway (`GW_DomainClear`) decides the path by `contextEnrichment.confidence`:

```mermaid
flowchart TB
    alarm["ALM-2026-0406-0042<br/>(BTS-KV-0447)"]
    orchestrator["Orchestrator<br/>pulls Incident + Context"]
    gateway{"GW_DomainClear<br/>XOR gateway"}
    fiber["fiber-agent<br/>structured prompts:<br/>- feasibility-eval<br/>- reconnect-exec<br/>- reconnect-3gpp"]
    negotiation["negotiation-agent<br/>structured prompts:<br/>- disambiguation-req"]

    alarm --> orchestrator
    orchestrator --> gateway
    gateway -->|"confidence &gt;= 0.5<br/>Branch A"| fiber
    gateway -->|"confidence &lt; 0.5<br/>Branch B"| negotiation
```

Every orchestrator → agent edge is preceded by **one call to this BPMN**.

Four compilation moments, driven by the Postman collection:

| # | Template | Profile | Mode | Agent | When |
|---|---|---|---|---|---|
| 1.1 | `fiber-feasibility-eval` | Negotiation-T | NL | fiber-agent | "Can you do this?" before committing execution |
| 1.2 | `fiber-reconnect-execute` | Task-T | NL | fiber-agent | Feasibility returned `yes` → perform the repair |
| 1.3 | `fiber-reconnect-execute-3gpp` | Task-T | HYBRID | fiber-agent | Alternative to 1.2 — NL **and** 3GPP TS 28.312 `intent3gpp` payload in the same prompt |
| 2.1 | `disambiguation-request` | Negotiation-T | NL | negotiation-agent | Context too weak to act → ask for missing facts |

## 2. What was simplified

This is a deliberately narrow slice. Full fault-resolution (FMS feed, KG/DT lookup, downstream execute-side, signed token lifecycle) is out of scope here:

| Area | Full scenario | This example |
|---|---|---|
| Alarm ingest | FMS feed with dedup and re-scoring | Single static alarm passed in `inputData.alarm`. |
| Context enrichment | Real Knowledge Graph + Digital Twin queries | Caller pre-populates `inputData.contextEnrichment`. |
| Gateway decision | Multi-signal (confidence, SLA, operator override) | Single numeric threshold `confidence >= 0.5` decided by caller; `branch` + `agentTo` arrive as request fields. |
| Agent mesh | Full Fabric Registry with `DISCOVER` across domains | Two agents hardcoded in `Parameters.agentRegistry`. |
| Token Authority | Signed, revocable, stored tokens | Stub `TKN-<UTC>` string. Only the "token issued" log line and shape are faithful. |
| Execute side | Agent receives prompt, executes, responds, orchestrator verifies | Out of scope — this example stops at "prompt compiled + token issued". |
| Error handling | Full precondition validation + proper HTTP status codes | Only "prompt declared on agent" is checked. Other failures surface as raw exceptions. |

## 3. What is mocked — and what each mock mirrors in A2A-T

Two blobs live as inline JSON inside BPMN `Parameters`: `agentRegistry` and `promptRegistry`. Neither shape is invented — both mirror concrete A2A-T files.

### 3.1 Agent Registry mock (`Parameters.agentRegistry`)

| Layer | A2A-T source | What the mock borrows |
|---|---|---|
| Data model | [`src/python/a2a_fabric/registry.py`](../../../src/python/a2a_fabric/registry.py) — `AgentRegistry`, `RegisteredAgent` | Entry shape: `agent_id`, `card`, `domains`, `layers`, `kinds`. Mock reduces to `{agentId → {card: {…}}}`. |
| Controller | [`src/python/a2a_fabric/server.py`](../../../src/python/a2a_fabric/server.py) — `FabricServer.handle_registry` | Real controller exposes four ops on one endpoint: `REGISTER`, `DISCOVER`, `STATUS_QUERY`, `DEREGISTER`. The mock only exercises **GET-by-id** (equivalent of `STATUS_QUERY` narrowed to `agent_id`). |
| Registration schema | [`specification/json/AgentRegistration.json`](../../../specification/json/AgentRegistration.json) | Envelope with `agent_id`, `card`, `health_endpoint`, `signing_key`. Mock keeps only `card`. |
| AgentCard shape | [`examples/wireless_agent/agent_card.json`](../../wireless_agent/agent_card.json) | Field layout: `name`, `description`, `url`, `skills[]`, `capabilities`, `structuredPrompts[]`, `securitySchemes`. |

**Dropped vs the real registry:** no `DISCOVER` filtering, no lifecycle states, no signing-key verification, no TTL / health pings.

### 3.2 Prompt Template Registry mock (`Parameters.promptRegistry`)

| Layer | A2A-T source | What the mock borrows |
|---|---|---|
| Data model | [`src/python/a2a_telecom/prompt.py`](../../../src/python/a2a_telecom/prompt.py) — `StructuredPrompt`, `Instruction`, `Variable` | Field-for-field: `name`, `version`, `profile`, `interaction_mode`, `instructions[]`. Added: `intent3gpp` (HYBRID / STRUCTURED modes). |
| Loader | [`src/python/a2a_telecom/prompt.py`](../../../src/python/a2a_telecom/prompt.py) — `load_template`, `parse_template` | The mock inlines the **parsed** result directly as JSON, skipping the file-system step. |
| Catalog pattern | [`src/python/a2a_fabric/catalog.py`](../../../src/python/a2a_fabric/catalog.py) | Shape of a future `/fabric/prompt-templates` REST surface. Mock keyed by template name. |
| Schemas | [`specification/json/FabricPrompt.json`](../../../specification/json/FabricPrompt.json), [`specification/json/Instruction.json`](../../../specification/json/Instruction.json) | Wire shape for when the registry moves behind REST. |
| InteractionMode enum | [`specification/a2a_telecom.proto`](../../../specification/a2a_telecom.proto); mapping at [`src/python/a2a_telecom/prompt.py`](../../../src/python/a2a_telecom/prompt.py) — `mode_map` | Accepted values: `NL`, `STRUCTURED`, `HYBRID`. |
| Source templates | [`templates/negotiation/feasibility.yaml`](../../../templates/negotiation/feasibility.yaml), [`templates/fault_repair.yaml`](../../../templates/fault_repair.yaml), [`templates/negotiation/information.yaml`](../../../templates/negotiation/information.yaml) | The four prompts registered in the mock are narrowed copies of these. |

**Dropped vs a real registry:** no versioning / diff, no schema validation on ingest, lookup by exact name only. Per-agent scoping is still enforced via `AgentCard.structuredPrompts[]` at `ValidatePromptDeclared` — the same contract a real registry would use.

## 4. How variable mapping works (the contribution)

A2A-T ships templates with `{{placeholders}}` but does not standardise *where the values come from*. This BPMN proposes a declarative mapping layer sitting between raw business objects and the resolved prompt, evaluated at runtime in `MapDataToVariables` bpnm parameter.

| Piece | Lives in | Purpose |
|---|---|---|
| **Template shell** | `Parameters.promptRegistry[templateName]` | Defines *what variables exist* and *where they sit* in the prompt. Uses `{{Variable Name}}` as pure naming tokens — no data, no defaults. |
| **Mapping table** | `Parameters.variableMappings[templateName]` | Per-template map: `{ "Variable Name": <source> }`. Source is either a JSONPath (starts with `$`) against `inputData`, or a literal string. |
| **Input data** | `CompilationRequest.inputData` (per request) | Business objects: `alarm`, `incident`, `contextEnrichment`, `feasibilityEvaluation`, `executionOrder`. |

Decoupling them means: *new domain object? → edit `variableMappings` only.* Template text and BPMN stay untouched. The same template can be used against different input shapes just by shipping a different mapping row.

## 5. Workflow — the seven tasks of `compile_structured_prompt.bpmn`

| Task | Purpose |
|---|---|
| `InitResult` | Seed `CompilationResult` with routing (`agentFrom`/`agentTo`/`gatewayId`/`branch`). |
| `ResolveAgentCard` | Mock `GET /fabric/agents/{agentTo}` → returns `AgentCard`. |
| `ValidatePromptDeclared` | Check `templateName ∈ AgentCard.structuredPrompts[]`. Throws `structured_prompt_not_declared` on miss. |
| `ResolveTemplate` | Mock `GET /fabric/prompt-templates/{templateName}` → returns `StructuredPrompt` shell with `{{placeholders}}`. |
| `MapDataToVariables` | See §4. |
| `GenerateToken` | Issue stub `tokenId` + `expiresAt`. |
| `ReturnResult` | Finalize. |

Each resolve-task has a commented `RestApi.SendGet(...)` line inside the code action, showing exactly how the inline-mock becomes a real REST call once the Fabric registry endpoints are available.

---

## 6. Running the collection

1. Import `compile_structured_prompt.postman_collection.json` into Postman.
2. Set the collection variables:
   - `host` — your platform host (e.g. `https://stage-api.example.com`).
   - `apiToken` — your Basic credential, ready-to-use as an `Authorization` header value. Include the `Basic ` prefix (the collection injects it verbatim).
3. Each request has a **saved example response** under its own name — you can read expected shape without hitting the platform.
4. For each successful request, the response body has:
   - `structuredPrompt.name` matching the `templateName` in the request body
   - `tokenId` starting with `TKN-`
   - For 1.3 only: `intent3gpp` non-null, valid JSON string

Endpoint path is visible in each URL on purpose — makes the REST contract explicit. Only the host changes across environments.

---

## 7. Known limitations

- Token is a stub (no signature, no store, no lifecycle).
- Only "prompt declared on agent" precondition is enforced. Other failures (agent not found, template not found) currently surface as raw platform exceptions.
- `STRUCTURED` interaction mode (pure 3GPP, no NL instructions) is not exercised — `HYBRID` covers that ground with NL fallback.
- Response-side of Negotiation-T (how the responder fills `{{Data Return Confirmation}}` etc.) is out of scope here; the compile layer intentionally leaves those unresolved.
- Downstream agent execution is out of scope — this BPMN stops at "prompt compiled + token issued".
