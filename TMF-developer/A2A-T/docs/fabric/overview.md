# Fabric-T Extension Specification

**Status**: Experimental  
**Version**: 1.0.0-draft

## 1. Overview

Fabric-T is the fourth profile in the A2A-T extension family. It provides agent
lifecycle management, registry, resource/tool catalog, and broker integration
for multi-agent telecom systems. The Trusted Layer profile adds end-to-end
attestation and secure passport forwarding for multi-hop agent chains.

### Extension URIs

| Profile | URI |
|---------|-----|
| Registry | `https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1` |
| Catalog | `https://github.com/a2a-t/extensions-telecom/fabric-t/catalog/v1` |
| Profile | `https://github.com/a2a-t/extensions-telecom/fabric-t/profile/v1` |

### Architecture

```mermaid
flowchart TB
    subgraph fabric["Agent Fabric (A2A Server)"]
        registry["Registry\n(/agents)"]
        catalog["Catalog\n(tools, LLMs)"]
        gw["AgentGateway\n(/a2a/{kid}/message:send)"]
        ca["Fabric CA\n(agent certs + JWS attestation)"]

        registry --> gw
        ca --> registry
        ca --> gw
    end

    provider1["Provider 1\n(mTLS + JWS)"]
    provider2["Provider 2\n(mTLS + JWS)"]
    provider3["Provider 3\n(mTLS + JWS)"]

    provider1 -->|"POST /agents"| registry
    provider2 -->|"POST /agents"| registry
    provider3 -->|"POST /agents"| registry

    consumer["Consumer Agent"]
    consumer -->|"POST /agents:search"| registry
    consumer -->|"POST /a2a/{kid}/message:send"| gw

    gw -->|"Forward to\nsupportedInterfaces[0].url"| backend["Agent Backend"]
```

## 2. Security Model

Fabric-T enforces two complementary security layers at registration time.

### Mutual TLS

All API endpoints require the client to present a certificate from the
configured provider CA chain. This authenticates the provider organization at
the transport layer before any application-level validation.

### JWS AgentCardSignature

Each registration payload carries a `signatures` array. The Fabric verifies
the JWS against `AGENT_FABRIC_PROVIDER_TRUST_BUNDLE` (a PEM bundle containing
the Root CA and Intermediate CA). The signature covers the canonical AgentCard
payload (sorted-key compact JSON, no `signatures` field, RS256/PKCS1v15+SHA256).

```mermaid
flowchart LR
    card["AgentCard\n(all fields except signatures)"]
    canonical["Canonical JSON\nsort_keys=True"]
    jws["JWS Flattened JSON\nprotected: {alg,kid,x5c}\nsignature: RS256"]
    fabric["Fabric API\nverify x5c → verify sig"]
    kid["Assign kid\n{org-slug}--{name-slug}-{8hex}"]

    card --> canonical --> jws --> fabric --> kid
```

### Agent `kid` (Canonical Routing Key)

On successful registration the Fabric mints a `kid` for each agent:

```
<org-slug>--<name-slug>-<8hex>
```

Example: `test-provider-1--wireless-agent-a1b2c3d4`

The `kid` is the stable routing key used in all subsequent API calls
(`/agents/{kid}`, `/a2a/{kid}/message:send`).

## 3. Schema Summary

### Enumerations (10)
AgentKind, AgentOperationalState, FunctionalScenario, GoalState, ObjectiveState,
MemoryType, LLMAccessMode, BrokerProtocol, FabricOperationType, CommunicationPattern

### Agent Profile Messages (11)
FabricAgentProfile, AgentAIModel, LLMLocator, MLModel, Deployment,
FabricCapability, Goal, Objective, UtilityMetric, AgentMemory, Rule

### Fabric Operation Messages (5)
FabricOperation, AgentRegistration, AgentDiscoveryFilter, FabricConfig, BrokerTopic

### Catalog Messages (5)
FabricResource, FabricTool, ToolInputParameter, ToolOutputSchema, FabricPrompt

### Communication Messages (3)
Escalation, Debate, Report

## 4. Trusted Layer (Fabric-T Extension)

The Trusted Layer profile (`a2a_trusted_flow.proto`, `a2a_secure_passport.proto`)
adds attestation and secure context forwarding for multi-hop agent chains. It
is defined in `specification/a2a_trusted_flow.proto` and
`specification/a2a_secure_passport.proto`.

```mermaid
sequenceDiagram
    participant O as Orchestrator Agent
    participant F as Agent Fabric
    participant A as Agent A
    participant B as Agent B

    O->>F: POST /a2a/{kidA}/message:send<br/>+ SecurePassport (process context + attestation)
    F->>A: Forward + inject Fabric attestation sig
    A->>F: POST /a2a/{kidB}/message:send<br/>+ updated SecurePassport
    F->>B: Forward + append attestation
    B-->>A: Response
    A-->>O: Aggregated response
```

Key messages:
- `ProcessContext` — BPMN process instance context (id, version, step, state)
- `SecurePassport` — accumulates `ProcessContext` + verified claims + evidence
  across hops; forwarded in each subsequent message

## 5. Hybrid Event Model

Fabric-T uses a hybrid event model combining A2A Event-T with Kafka/MQTT:

| Use Case | Protocol | Reason |
|----------|----------|--------|
| Agent-to-agent subscriptions | A2A Event-T | Targeted, condition-based |
| Fabric broadcasts (registration) | Kafka/MQTT | Fan-out to all agents |
| Catalog update notifications | Kafka/MQTT | Low-latency broadcast |
| Telecom event notifications | A2A Event-T | Rich metadata, task integration |

### Broker Topics

| Topic | Content |
|-------|---------|
| `fabric.agent` | Agent registration/deregistration events |
| `fabric.tool` | Tool catalog updates |
| `fabric.resource` | Resource catalog updates |
| `fabric.model` | LLM locator updates |

## 6. Relationship to A2A-T

Fabric-T complements the three A2A-T profiles:
- **Task-T**: Fabric discovers agents, Task-T structures the work
- **Event-T**: Fabric broadcasts use broker, Event-T handles targeted subscriptions
- **Negotiation-T**: Fabric-discovered agents negotiate via Negotiation-T
- **Trusted Layer**: Fabric attests each hop; Secure Passport carries verified context

## 7. References

- [A2A-T Specification](../specification.md)
- [Registration Guide](registration.md)
- [Agent Card Mapping](agent-card-mapping.md)
- [Migration Guide](migration.md)
- [REST API Overview](../rest-api/overview.md)
