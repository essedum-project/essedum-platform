# Migration Guide: agent-api to A2A + Fabric-T

This guide helps teams migrate from the agent-api REST API to the A2A + A2A-T + Fabric-T protocol stack.

## Overview of Changes

| Aspect | agent-api | A2A + Fabric-T |
|--------|-----------|----------------|
| Total endpoints | 41 custom REST | 11 A2A core + 28 Fabric-T = 39 |
| Communication | 6 custom endpoints | 2 A2A (SendMessage + Stream) with extensions |
| Schema | OpenAPI 3.0.3 only | Protobuf (normative) + OpenAPI (derived) |
| Streaming | Not supported | SSE via `POST /message:stream` |
| Extension mechanism | None | `A2A-Extensions` header + metadata |
| Security | Not defined | OAuth2, mTLS, OIDC, API Key |
| Interoperability | agent-api specific | Any A2A client |
| Agent identity | Custom `Agent` schema | A2A `AgentCard` + Fabric-T profile |

## Endpoint Migration

### Agent Registry

| agent-api | A2A + Fabric-T | Notes |
|-----------|----------------|-------|
| `PUT /agents` | `POST /fabric/v1/agents` | Register agent |
| `POST /agents` (filter) | `POST /fabric/v1/agents:search` | Discover agents |
| `GET /agents/{id}` | `GET /fabric/v1/agents/{agentId}` | Get agent |
| `DELETE /agents/{id}` | `DELETE /fabric/v1/agents/{agentId}` | Deregister |

### Communication Patterns

| agent-api | A2A + Fabric-T | Extension |
|-----------|----------------|-----------|
| `POST /chat` | `POST /message:send` | None (standard A2A) |
| `POST /delegate` | `POST /message:send` | Task-T metadata |
| `POST /negotiate` | `POST /message:send` | Negotiation-T metadata |
| `POST /escalate` | `POST /message:send` | Fabric-T Escalation metadata |
| `POST /debate` | `POST /message:send` | Fabric-T Debate metadata |
| `POST /report` | A2A push notification | Fabric-T Report metadata |

### Catalog Operations

| agent-api | A2A + Fabric-T |
|-----------|----------------|
| `PUT /resources` | `POST /fabric/v1/resources` |
| `GET /resources` | `GET /fabric/v1/resources` |
| `PUT /tools` | `POST /fabric/v1/tools` |
| `GET /tools` | `GET /fabric/v1/tools` |
| `PUT /llms` | `POST /fabric/v1/llms` |

## Schema Migration

### Agent → AgentCard + Fabric-T

**Before (agent-api):**
```json
{
  "name": "Wireless Agent",
  "kind": "UTILITY_BASED",
  "state": "ACTIVE",
  "functional_scenario": "FAULT_MANAGEMENT",
  "deployment": {"layer": "RESOURCE", "domain": "WIRELESS", "region": "Dublin"}
}
```

**After (A2A + Fabric-T):**
```json
{
  "name": "Wireless Agent",
  "capabilities": {
    "extensions": [{
      "uri": ".../fabric-t/profile/v1",
      "params": {
        "agentKind": "AGENT_KIND_UTILITY_BASED",
        "operationalState": "AGENT_OPERATIONAL_STATE_ACTIVE",
        "functionalScenario": "FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT",
        "deployment": {
          "layer": "NETWORK_LAYER_NETWORK",
          "domain": "NETWORK_DOMAIN_RAN",
          "region": "Dublin"
        }
      }
    }]
  }
}
```

### Communication: delegate → SendMessage + Task-T

**Before:**
```http
POST /delegate
{"task": "Diagnose fault", "target_agent": "transport-agent"}
```

**After:**
```http
POST /message:send
A2A-Extensions: .../task-t/nl/v1

{"message": {"parts": [{"text": "Diagnose fault", "metadata": {
  ".../task-t/nl/v1": {"taskDescription": "Diagnose fault", "targetType": "TELECOM_TASK_TYPE_FAULT_MANAGEMENT"}
}}]}}
```

## Event Model Migration

**Before:** Kafka/MQTT only
**After:** Hybrid model — A2A Event-T for targeted subscriptions + Kafka/MQTT for fabric broadcasts

Use Event-T when:
- Agent-to-agent targeted subscriptions
- Condition-based notifications with telecom event types
- Integration with A2A task lifecycle

Use Kafka/MQTT when:
- Fabric-wide broadcasts (agent registration, catalog updates)
- High-frequency event streams
- Multiple subscribers for same event

## Step-by-Step Migration Checklist

1. [ ] Create A2A Agent Card from agent-api Agent schema (see [mapping doc](agent-card-mapping.md))
2. [ ] Add Fabric-T extension declarations to Agent Card
3. [ ] Replace `PUT /agents` with Fabric registration via `POST /fabric/v1/agents`
4. [ ] Replace `POST /chat` with A2A `SendMessage`
5. [ ] Replace `POST /delegate` with `SendMessage` + Task-T metadata
6. [ ] Replace `POST /negotiate` with `SendMessage` + Negotiation-T metadata
7. [ ] Replace `POST /escalate` with `SendMessage` + Fabric-T Escalation
8. [ ] Replace `POST /debate` with `SendMessage` + Fabric-T Debate
9. [ ] Replace `POST /report` with A2A push notification + Fabric-T Report
10. [ ] Migrate catalog endpoints to Fabric-T REST API
11. [ ] Set up hybrid event model (Event-T + broker)
12. [ ] Test end-to-end with Fabric server

## Benefits of Migration

- **Interoperability**: Any A2A-compatible client can communicate with your agents
- **Streaming**: SSE support for real-time task updates
- **Security**: Built-in OAuth2, mTLS, OIDC support
- **Extensibility**: Add new capabilities via extension metadata without API changes
- **Standards alignment**: TM Forum + Linux Foundation governance
