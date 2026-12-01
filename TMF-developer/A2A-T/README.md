# A2A-T: Agent-to-Agent Protocol for Telecoms

> **Experimental Extension** — This is an experimental extension of the [A2A protocol](https://a2a-protocol.org/) based on TM Forum specifications IG1251E, IG1453, and IG1453A. It is not yet part of the official A2A project.

## What is A2A-T?

A2A-T extends the Linux Foundation's A2A protocol with telecom-specific concepts for multi-agent systems in autonomous networks. It defines three independent extension profiles and one fabric layer:

| Profile | Purpose |
|---------|---------|
| **Task-T** | Telecom task structuring with eTOM-aligned domain types, network context, constraints, and 3GPP intent support |
| **Event-T** | Event subscription and notification for network incidents, energy, performance, and security events |
| **Negotiation-T** | Multi-round negotiation for goal clarification, feasibility assessment, and information supplementation |
| **Fabric-T** | Agent lifecycle management, registry, discovery, routing, and trusted-layer attestation for multi-agent systems |

## Extension URIs

| Profile | Mode | URI |
|---------|------|-----|
| Task-T | NL | `https://github.com/a2a-t/extensions-telecom/task-t/nl/v1` |
| Task-T | 3GPP | `https://github.com/a2a-t/extensions-telecom/task-t/3gpp-intent/v19` |
| Event-T | NL | `https://github.com/a2a-t/extensions-telecom/event-t/nl/v1` |
| Event-T | 3GPP | `https://github.com/a2a-t/extensions-telecom/event-t/3gpp-intent/v19` |
| Negotiation-T | NL | `https://github.com/a2a-t/extensions-telecom/negotiation-t/nl/v1` |
| Fabric-T Registry | — | `https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1` |

## Quick Start

### Install

```bash
pip install -e src/python/
```

### Register an Agent

```python
import ssl, json
from urllib import request

# Build per-provider mTLS context
ctx = ssl.create_default_context()
ctx.load_cert_chain(
    certfile="/opt/ca/intermediate/certs/My-Provider.cert.pem",
    keyfile="/opt/ca/intermediate/private/My-Provider.key.pem",
)

payload = json.dumps({
    "agent_card": {
        "name": "My Agent",
        "description": "Telecom agent for fault management",
        "version": "1.0.0",
        "provider": {"organization": "My-Provider", "url": "https://my-provider.example.com"},
        "capabilities": {"streaming": False},
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/plain"],
        "skills": [
            {"id": "fault-management", "name": "Fault Management",
             "description": "RAN domain fault detection and resolution",
             "tags": ["fault", "RAN", "diagnosis"]},
        ],
        "supportedInterfaces": [
            {"url": "https://my-host:50001/a2a", "protocolBinding": "HTTP+JSON",
             "protocolVersion": "1.0"}
        ],
        "signatures": [
            # Build with build_provider_signature() — see docs/fabric/registration.md
        ],
    },
    "fabric_profile": {
        "agentKind": "AGENT_KIND_UTILITY_BASED",
        "functionalScenario": "FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT",
        "deployment": {"domain": "NETWORK_DOMAIN_RAN", "layer": "NETWORK_LAYER_NETWORK",
                       "region": "Dublin", "url": "https://my-host:50001/a2a"},
    },
}).encode()

req = request.Request(
    "https://agent-fabric-api.boyle-rc.org/agents",
    data=payload,
    headers={"Content-Type": "application/json",
             "A2A-Extensions": "https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1"},
    method="POST",
)
with request.urlopen(req, context=ctx) as resp:
    result = json.loads(resp.read())
    print(result["kid"])   # e.g. "my-provider--my-agent-a1b2c3d4"
```

### Send a Telecom Task

```python
from a2a_telecom.task_t import (
    TelecomTask, TelecomTaskType, TaskConstraints, TaskPriority,
    serialize_telecom_task,
)
from a2a_telecom.extension import TASK_T_NL_URI, set_extension_metadata

task = TelecomTask(
    task_description="Diagnose fault on cell site DUB-RAN-042",
    target_type=TelecomTaskType.FAULT_MANAGEMENT,
    constraints=TaskConstraints(priority=TaskPriority.HIGH),
)

part = {"text": task.task_description}
set_extension_metadata(part, TASK_T_NL_URI, serialize_telecom_task(task))

send_payload = {
    "jsonrpc": "2.0", "id": "req-1", "method": "a2a.SendMessage",
    "params": {"message": {"messageId": "msg-1", "role": "ROLE_USER",
                           "parts": [part], "extensions": [TASK_T_NL_URI]}},
}
# POST to /a2a/{transport_kid}/message:send with provider mTLS context
```

## Repository Structure

```mermaid
flowchart TB
    repo["A2A-T repository"]

    subgraph spec["specification/"]
        a2a["a2a.proto\nCore A2A"]
        a2at["a2a_telecom.proto\nTask-T / Event-T / Negotiation-T"]
        a2af["a2a_fabric.proto\nFabric-T"]
        a2aagp["a2a_agp.proto\nAGP extensions"]
        a2atf["a2a_trusted_flow.proto\nTrusted Layer flow"]
        a2asp["a2a_secure_passport.proto\nSecure Passport"]
        buf["buf.yaml + buf.lock\nBuf configuration"]
        bufgen["buf.gen.yaml\nCode generation"]
        json_["json/\nGenerated JSON Schema"]
    end

    subgraph py["src/python/"]
        a2at_pkg["a2a_telecom/\nTask-T / Event-T / Negotiation-T"]
        a2af_pkg["a2a_fabric/\nFabric-T client + server"]
        tests["tests/\nUnit + E2E tests"]
    end

    subgraph templates["templates/"]
        tmpl["IG1453A prompt templates"]
    end

    subgraph docs["docs/"]
        specDoc["specification.md"]
        devGuide["developer-guide.md"]
        fabric_["fabric/\nFabric-T docs"]
        restapi["rest-api/\nAPI reference"]
        scenarios["scenarios/\nScenario walkthroughs"]
        trusted["trusted-layer/\nTrusted Layer profile"]
        bpmn["bpmn-mapping/\nBPMN → A2A-T mapping"]
    end

    repo --> spec
    repo --> py
    repo --> templates
    repo --> docs
```

## Documentation

- [Extension Specification](docs/specification.md) — Normative spec for all profiles
- [Developer Guide](docs/developer-guide.md) — How to use A2A-T with code examples
- **Fabric-T**:
  - [Overview](docs/fabric/overview.md) — Architecture, security model, Trusted Layer
  - [Registration Guide](docs/fabric/registration.md) — mTLS + JWS registration flow
  - [REST API Overview](docs/rest-api/overview.md) — Endpoint reference
  - [REST API Examples](docs/rest-api/examples.md) — curl examples
  - [Agent Card Mapping](docs/fabric/agent-card-mapping.md) — Field mapping reference
  - [Migration Guide](docs/fabric/migration.md) — agent-api → A2A + Fabric-T
- [Template Reference](docs/templates/) — IG1453A prompt template documentation
- [E2E Test](E2E_TEST.md) — Live integration test guide (cross-domain fault management)
- [Echo Test](ECHO_TEST.md) — Interactive echo test against a live CRM Agent
- **Scenarios**:
  - [Cross-Domain Fault Management](docs/scenarios/fault-management.md)
  - [Fault-Triggered Energy Saving](docs/scenarios/energy-saving.md)
  - [Customer Complaint Resolution](docs/scenarios/complaint-handling.md)
  - [Private Line Service Delivery](docs/scenarios/service-delivery.md)

## A2A Protocol — Mandatory Fields

Sourced from [`specification/a2a.proto`](specification/a2a.proto) (`REQUIRED` field-behavior annotations).

### AgentCard

| Field | Type | Notes |
|-------|------|-------|
| `name` | string | Human-readable agent name |
| `description` | string | Agent purpose for humans and other agents |
| `version` | string | Agent version, e.g. `"1.0.0"` |
| `supported_interfaces` | AgentInterface[] | Ordered endpoint list; first entry is preferred |
| `capabilities` | AgentCapabilities | Streaming, push-notification, and extension flags |
| `default_input_modes` | string[] | MIME types accepted as input across all skills |
| `default_output_modes` | string[] | MIME types produced as output across all skills |
| `skills` | AgentSkill[] | At least one skill must be declared |

#### AgentInterface (each entry in `supported_interfaces`)

| Field | Type | Notes |
|-------|------|-------|
| `url` | string | Absolute HTTPS URL of the A2A endpoint |
| `protocol_binding` | string | `JSONRPC`, `GRPC`, or `HTTP+JSON` |
| `protocol_version` | string | A2A protocol version, e.g. `"1.0"` |

#### AgentSkill (each entry in `skills`)

| Field | Type | Notes |
|-------|------|-------|
| `id` | string | Unique skill identifier |
| `name` | string | Human-readable skill name |
| `description` | string | Detailed skill description |
| `tags` | string[] | Keywords describing the skill's capabilities |

### Message

| Field | Type | Notes |
|-------|------|-------|
| `message_id` | string | Client-generated unique identifier (UUID) |
| `role` | Role | `ROLE_USER` (client→agent) or `ROLE_AGENT` (agent→client) |
| `parts` | Part[] | Message content; at least one Part required |

### Task

| Field | Type | Notes |
|-------|------|-------|
| `id` | string | Server-generated unique identifier (UUID) |
| `status` | TaskStatus | Current task state |

#### TaskStatus (nested in `status`)

| Field | Type | Notes |
|-------|------|-------|
| `state` | TaskState | One of `SUBMITTED`, `WORKING`, `COMPLETED`, `FAILED`, `CANCELED`, `INPUT_REQUIRED`, `REJECTED`, `AUTH_REQUIRED` |

## TM Forum Specifications

- **IG1251E** — Multi-Agent Architectures v1.1.0
- **IG1453** — A2A-T Protocol v2.1.0
- **IG1453A** — Structured Prompt v1.1.0

## License

RAND (Reasonable and Non-Discriminatory)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines on how to contribute.
