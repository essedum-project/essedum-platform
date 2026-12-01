# A2A Extension Proposal: Telecom Domain (A2A-T)

> This document is a draft proposal to be submitted as an issue in `a2aproject/A2A` once a maintainer sponsor is secured.

## Abstract

A2A-T is a telecom-domain extension for the A2A protocol that introduces structured task metadata, event subscription, and multi-round negotiation patterns for multi-agent systems in autonomous networks. Based on TM Forum specifications IG1251E, IG1453, and IG1453A.

## Motivation

The A2A core protocol provides excellent agent-to-agent communication primitives but lacks telecom-specific capabilities:

| Requirement | A2A Core | A2A-T Solution |
|-------------|----------|----------------|
| ICT-specific prompts & terminology | **Gap** | StructuredPrompt framework with telecom templates |
| Multi-round task negotiation | Only `INPUT_REQUIRED` for basic Q&A | Negotiation-T profile with 3 negotiation types |
| Event subscription & notification | Partial (push notifications) | Event-T profile with telecom event types and conditions |
| Cross-domain coordination | No domain concept | NetworkDomain, NetworkLayer enums, EnvironmentalInfo |
| 3GPP intent compatibility | No 3GPP awareness | intent_3gpp field with TS 28.312 support |
| Agent registration & discovery | Supported (AgentCard) | Extended with TelecomAgentProfile metadata |

## Technical Approach

Three independent extension profiles, each activated via its own URI:

1. **Task-T** — Telecom task structuring with eTOM-aligned domain types, target objects, environmental context, constraints, and expected output format
2. **Event-T** — Event subscription with telecom event subjects (incident, energy, performance, security, configuration) and threshold-based notification conditions
3. **Negotiation-T** — Multi-round negotiation supporting target clarification, feasibility assessment, and information supplementation

### Key Design Decisions
- All data in `metadata` maps (no core schema modifications)
- ProtoJSON serialization following ADR-001
- Dual-mode: natural language and 3GPP intent
- Profile independence: agents may support any combination

## Specification References

- IG1251E — Multi-Agent Architectures v1.1.0 (TM Forum)
- IG1453 — A2A-T Protocol v2.1.0 (TM Forum)
- IG1453A — Structured Prompt v1.1.0 (TM Forum)

## Implementation Status

Reference implementation available at: [https://github.com/a2a-t/a2a-t-python](https://github.com/a2a-t/a2a-t-python)

- Normative proto specification (`a2a_telecom.proto`)
- Python reference implementation with all three profiles
- 12 IG1453A prompt templates
- 84 automated tests (unit + integration + interop + 3GPP)
- 4 scenario walkthroughs with wire format examples
- 3 example agents

## Extension URIs

| Profile | URI |
|---------|-----|
| Task-T (NL) | `https://github.com/a2a-t/extensions-telecom/task-t/nl/v1` |
| Task-T (3GPP) | `https://github.com/a2a-t/extensions-telecom/task-t/3gpp-intent/v19` |
| Event-T (NL) | `https://github.com/a2a-t/extensions-telecom/event-t/nl/v1` |
| Event-T (3GPP) | `https://github.com/a2a-t/extensions-telecom/event-t/3gpp-intent/v19` |
| Negotiation-T (NL) | `https://github.com/a2a-t/extensions-telecom/negotiation-t/nl/v1` |

## Requested Outcome

Creation of `experimental-ext-telecom` repository under the `a2aproject` GitHub organization, following the [A2A Extension Governance](https://github.com/a2aproject/A2A/blob/main/docs/topics/extensions.md) framework.

## Graduation Criteria (Future)

- Production-quality reference implementation
- Documentation on A2A website
- Evidence of adoption by telecom operators
- Proposed maintainers from telecom industry
