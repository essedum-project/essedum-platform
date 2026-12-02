# A2A-T: Agent-to-Agent Protocol for Telecoms

> **Experimental Extension** — This is an experimental extension of the [A2A protocol](https://a2a-protocol.org/) based on TM Forum specifications IG1251E, IG1453, and IG1453A. It is not yet part of the official A2A project.

## What is A2A-T?

A2A-T extends the Linux Foundation's A2A protocol with telecom-specific concepts for multi-agent systems in autonomous networks. It defines three independent extension profiles:

| Profile | Purpose |
|---------|---------|
| **Task-T** | Telecom task structuring with eTOM-aligned domain types, network context, constraints, and 3GPP intent support |
| **Event-T** | Event subscription and notification for network incidents, energy, performance, and security events |
| **Negotiation-T** | Multi-round negotiation for goal clarification, feasibility assessment, and information supplementation |

## Extension URIs

| Profile | Mode | URI |
|---------|------|-----|
| Task-T | NL | `https://github.com/a2a-t/extensions-telecom/task-t/nl/v1` |
| Task-T | 3GPP | `https://github.com/a2a-t/extensions-telecom/task-t/3gpp-intent/v19` |
| Event-T | NL | `https://github.com/a2a-t/extensions-telecom/event-t/nl/v1` |
| Event-T | 3GPP | `https://github.com/a2a-t/extensions-telecom/event-t/3gpp-intent/v19` |
| Negotiation-T | NL | `https://github.com/a2a-t/extensions-telecom/negotiation-t/nl/v1` |

## Quick Start

### Install

```bash
pip install -e src/python/
```

### Configure Agent Card

```python
from a2a_telecom.agent_card import TelecomAgentProfile, build_agent_card
from a2a_telecom.task_t import NetworkDomain, NetworkLayer
from a2a_telecom.extension import TASK_T_NL_URI

profile = TelecomAgentProfile(
    management_domains=[NetworkDomain.RAN],
    network_layer=NetworkLayer.NETWORK,
)

card = build_agent_card(
    {"name": "My Agent", "description": "RAN fault agent", "version": "1.0"},
    profile,
    extensions={TASK_T_NL_URI},
)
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
```

## Repository Structure

```mermaid
flowchart TB
    repo["A2A-T repository"]
    specification["specification/"]
    proto["a2a_telecom.proto<br/>Normative proto3 specification"]
    buf["buf.yaml<br/>Buf package configuration"]
    bufGen["buf.gen.yaml<br/>Code generation config"]
    jsonSchema["json/<br/>Generated JSON Schema"]

    python["src/python/a2a_telecom/<br/>Python reference implementation"]
    extension["extension.py<br/>Extension URI handling"]
    taskT["task_t.py<br/>Task-T profile handler"]
    eventT["event_t.py<br/>Event-T profile handler"]
    negotiationT["negotiation_t.py<br/>Negotiation-T profile handler"]
    prompt["prompt.py<br/>IG1453A structured prompt renderer"]
    agentCard["agent_card.py<br/>Telecom Agent Card builder"]

    templates["templates/<br/>IG1453A prompt templates"]

    docs["docs/"]
    specDoc["specification.md<br/>Extension specification"]
    devGuide["developer-guide.md<br/>Developer guide"]
    scenarios["scenarios/<br/>End-to-end scenario walkthroughs"]
    templateDocs["templates/<br/>Template reference docs"]

    repo --> specification
    repo --> python
    repo --> templates
    repo --> docs

    specification --> proto
    specification --> buf
    specification --> bufGen
    specification --> jsonSchema

    python --> extension
    python --> taskT
    python --> eventT
    python --> negotiationT
    python --> prompt
    python --> agentCard

    docs --> specDoc
    docs --> devGuide
    docs --> scenarios
    docs --> templateDocs
```

## Documentation

- [Extension Specification](docs/specification.md) — Normative spec for all three profiles
- [Developer Guide](docs/developer-guide.md) — How to use A2A-T with code examples
- [Template Reference](docs/templates/) — IG1453A prompt template documentation
- Scenarios:
  - [Cross-Domain Fault Management](docs/scenarios/fault-management.md)
  - [Fault-Triggered Energy Saving](docs/scenarios/energy-saving.md)
  - [Customer Complaint Resolution](docs/scenarios/complaint-handling.md)
  - [Private Line Service Delivery](docs/scenarios/service-delivery.md)

## TM Forum Specifications

- **IG1251E** — Multi-Agent Architectures v1.1.0
- **IG1453** — A2A-T Protocol v2.1.0
- **IG1453A** — Structured Prompt v1.1.0

## License

RAND (Reasonable and Non-Discriminatory)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines on how to contribute.
