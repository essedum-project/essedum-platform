# Fabric-T Extension Specification

**Status**: Experimental  
**Version**: 1.0.0-draft

## 1. Overview

Fabric-T is the fourth profile in the A2A-T extension family. It provides agent lifecycle management, registry, resource/tool catalog, and broker integration for multi-agent telecom systems.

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
        registry["Registry<br/>(agents)"]
        catalog["Catalog<br/>(tools, LLMs)"]
        broker["Broker<br/>(Kafka/MQTT)"]
        fabricInterface["A2A + Fabric-T interface"]

        registry --> fabricInterface
        catalog --> fabricInterface
        broker --> fabricInterface
    end

    fabricInterface --> wireless["Wireless Agent"]
    fabricInterface --> transport["Transport Agent"]
    fabricInterface --> core["Core Agent"]
```

## 2. Schema Summary

### Enumerations (10)
AgentKind, AgentOperationalState, FunctionalScenario, GoalState, ObjectiveState, MemoryType, LLMAccessMode, BrokerProtocol, FabricOperationType, CommunicationPattern

### Agent Profile Messages (11)
FabricAgentProfile, AgentAIModel, LLMLocator, MLModel, Deployment, FabricCapability, Goal, Objective, UtilityMetric, AgentMemory, Rule

### Fabric Operation Messages (5)
FabricOperation, AgentRegistration, AgentDiscoveryFilter, FabricConfig, BrokerTopic

### Catalog Messages (5)
FabricResource, FabricTool, ToolInputParameter, ToolOutputSchema, FabricPrompt

### Communication Messages (3)
Escalation, Debate, Report

## 3. Hybrid Event Model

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

## 4. Relationship to A2A-T

Fabric-T complements the three A2A-T profiles:
- **Task-T**: Fabric discovers agents, Task-T structures the work
- **Event-T**: Fabric broadcasts use broker, Event-T handles targeted subscriptions
- **Negotiation-T**: Fabric-discovered agents negotiate via Negotiation-T

## 5. References

- [A2A-T Specification](../specification.md)
- [Agent Card Mapping](agent-card-mapping.md)
- [Migration Guide](migration.md)
