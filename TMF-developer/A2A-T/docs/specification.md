# A2A-T Extension Specification

**Status**: Experimental  
**Version**: 1.0.0-draft  
**Date**: 2026-04-02  

## 1. Introduction

A2A-T (Agent-to-Agent Protocol for Telecoms) is a formal extension of the Linux Foundation A2A protocol that introduces telecom-specific concepts, structured prompts, and interaction patterns for multi-agent systems in autonomous networks.

The extension is defined by three TM Forum specifications:
- **IG1251E** — Multi-Agent Architectures v1.1.0
- **IG1453** — A2A-T Protocol v2.1.0
- **IG1453A** — Structured Prompt v1.1.0

### 1.1 Conformance

The key words "MUST", "SHOULD", "MAY", "MUST NOT", and "SHOULD NOT" in this document are to be interpreted as described in [RFC 2119](https://tools.ietf.org/html/rfc2119).

## 2. Extension URIs and Versioning

Each extension profile is identified by a unique URI. Agents declare supported profiles via `AgentExtension` objects in `capabilities.extensions[]` and activate them per-request via the `A2A-Extensions` HTTP header.

| Profile | Mode | URI |
|---------|------|-----|
| Task-T | NL | `https://github.com/a2a-t/extensions-telecom/task-t/nl/v1` |
| Task-T | 3GPP Intent | `https://github.com/a2a-t/extensions-telecom/task-t/3gpp-intent/v19` |
| Event-T | NL | `https://github.com/a2a-t/extensions-telecom/event-t/nl/v1` |
| Event-T | 3GPP Intent | `https://github.com/a2a-t/extensions-telecom/event-t/3gpp-intent/v19` |
| Negotiation-T | NL | `https://github.com/a2a-t/extensions-telecom/negotiation-t/nl/v1` |

> After TSC graduation, URIs will migrate to `https://a2a-protocol.org/extensions/telecom/...`

### 2.1 Versioning Policy

- URI path includes the major version (e.g., `/v1`)
- Minor/patch changes are backward-compatible within the same URI
- Breaking changes require a new URI version

## 3. Activation Protocol

### 3.1 Request Activation

Clients activate extensions via the `A2A-Extensions` HTTP header:

```http
POST /message:send HTTP/1.1
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/task-t/nl/v1,
                https://github.com/a2a-t/extensions-telecom/negotiation-t/nl/v1
```

Clients MUST also list activated extensions in `message.extensions[]`.

### 3.2 Response Confirmation

Servers echo the extensions they actually processed:

```http
HTTP/1.1 200 OK
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/task-t/nl/v1
```

### 3.3 Graceful Degradation

Servers that do not recognize an extension URI MUST ignore it and process the request using core A2A functionality only. Extension activation MUST NOT be required for basic A2A communication.

## 4. Metadata Namespacing

Extension data is carried in the `metadata` maps on `Message`, `Part`, and `Artifact` objects. The extension URI serves as the namespace key:

```json
{
  "parts": [{
    "text": "Diagnose fault INC-001",
    "metadata": {
      "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
        "taskDescription": "Diagnose fault INC-001",
        "targetType": "TELECOM_TASK_TYPE_FAULT_MANAGEMENT"
      }
    }
  }]
}
```

Servers MUST NOT modify metadata keys belonging to other extensions.

## 5. Profile 1: Task-T

The Task-T profile provides telecom-domain structuring for A2A tasks.

### 5.1 TelecomTask

The primary metadata payload carried in `message.parts[].metadata[task-t-uri]`.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `taskDescription` | string | **MUST** | Fundamental task requirements |
| `targetType` | TelecomTaskType | MAY | eTOM-aligned task domain |
| `targetObject` | TargetObject | MAY | Task target identification |
| `environmentalInfo` | EnvironmentalInfo | MAY | Execution context |
| `constraints` | TaskConstraints | MAY | Execution constraints |
| `expectedOutput` | ExpectedOutput | MAY | Output format spec |
| `structuredPrompt` | StructuredPrompt | MAY | IG1453A prompt |
| `intent3gpp` | object | MAY | 3GPP TS 28.312 intent payload |
| `interactionMode` | InteractionMode | MAY | Content format mode |

### 5.2 TelecomTaskType

eTOM-aligned task domain categories:

| Value | Description |
|-------|-------------|
| `TELECOM_TASK_TYPE_FAULT_MANAGEMENT` | Fault management and diagnosis |
| `TELECOM_TASK_TYPE_FAULT_REPAIR` | Fault repair operations |
| `TELECOM_TASK_TYPE_COMPLAINT_HANDLING` | Customer complaint handling |
| `TELECOM_TASK_TYPE_PERFORMANCE_OPTIMIZATION` | Network performance optimization |
| `TELECOM_TASK_TYPE_ENERGY_EFFICIENCY` | Energy efficiency optimization |
| `TELECOM_TASK_TYPE_SERVICE_DELIVERY` | End-to-end service delivery |
| `TELECOM_TASK_TYPE_CONFIGURATION_MANAGEMENT` | Network configuration management |

### 5.3 Supporting Types

**TargetObject**: Identifies the task target (incident ID, ticket number, etc.)

| Field | Type | Description |
|-------|------|-------------|
| `identifier` | string | Target identifier |
| `objectType` | string | Target type category |
| `description` | string | Natural language description |
| `attributes` | object | Additional structured attributes |

**EnvironmentalInfo**: Execution context.

| Field | Type | Description |
|-------|------|-------------|
| `eventTime` | string (ISO 8601) | Triggering event timestamp |
| `location` | string | Geographic/logical location |
| `domains` | NetworkDomain[] | Network domains involved |
| `relatedAgents` | string[] | Related agent identifiers |
| `networkLayer` | NetworkLayer | Network architecture layer |
| `additionalContext` | object | Extra context key-value pairs |

**TaskConstraints**: Execution constraints.

| Field | Type | Description |
|-------|------|-------------|
| `priority` | TaskPriority | HIGH, MEDIUM, or LOW |
| `timeLimit` | string (ISO 8601 duration) | Maximum completion time |
| `performanceRequirements` | string[] | SLA targets |
| `resourceConstraints` | object | Resource limitations |

**ExpectedOutput**: Output format specification.

| Field | Type | Description |
|-------|------|-------------|
| `formatDescription` | string | Anticipated output format |
| `outputSchema` | object | Structured output schema |

### 5.4 Wire Format Example

```json
{
  "taskDescription": "Diagnose fault on cell site DUB-RAN-042",
  "targetType": "TELECOM_TASK_TYPE_FAULT_MANAGEMENT",
  "targetObject": {
    "identifier": "INC-2026-001234",
    "objectType": "incident"
  },
  "environmentalInfo": {
    "eventTime": "2026-04-02T10:15:00Z",
    "location": "Dublin, Ireland",
    "domains": ["NETWORK_DOMAIN_RAN"],
    "networkLayer": "NETWORK_LAYER_NETWORK"
  },
  "constraints": {
    "priority": "TASK_PRIORITY_HIGH",
    "timeLimit": "PT2H"
  },
  "expectedOutput": {
    "formatDescription": "Root cause analysis with repair recommendations"
  },
  "interactionMode": "INTERACTION_MODE_NATURAL_LANGUAGE"
}
```

## 6. Profile 2: Event-T

The Event-T profile enables event subscription and notification between telecom agents.

### 6.1 EventSubscription

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `subscriptionInstructions` | string | **MUST** | Subscription requirements |
| `eventSubject` | TelecomEventSubject | MAY | Event type filter |
| `notificationConditions` | NotificationCondition[] | MAY | Trigger conditions |
| `associatedObjects` | AssociatedObject[] | MAY | Monitored objects |
| `reportingFormat` | string | MAY | Event data format |
| `status` | SubscriptionStatus | — | Lifecycle state |

### 6.2 TelecomEvent

| Field | Type | Description |
|-------|------|-------------|
| `eventId` | string | Unique event identifier |
| `subject` | TelecomEventSubject | Event category |
| `eventTime` | string (ISO 8601) | Event occurrence timestamp |
| `summary` | string | Human-readable summary |
| `severity` | string | Event severity |
| `affectedObjects` | AssociatedObject[] | Affected network objects |
| `eventData` | object | Structured event data |
| `subscriptionId` | string | Triggering subscription reference |

### 6.3 TelecomEventSubject

| Value | Description |
|-------|-------------|
| `TELECOM_EVENT_SUBJECT_INCIDENT` | Network incident/fault |
| `TELECOM_EVENT_SUBJECT_ENERGY_EFFICIENCY` | Energy efficiency event |
| `TELECOM_EVENT_SUBJECT_PERFORMANCE` | Performance/quality event |
| `TELECOM_EVENT_SUBJECT_SECURITY` | Security event |
| `TELECOM_EVENT_SUBJECT_CONFIGURATION` | Configuration change |

### 6.4 Wire Format Example

**Subscription:**
```json
{
  "subscriptionInstructions": "Notify on critical RAN incidents in Dublin",
  "eventSubject": "TELECOM_EVENT_SUBJECT_INCIDENT",
  "notificationConditions": [{
    "parameter": "severity",
    "threshold": ">= critical"
  }],
  "associatedObjects": [{
    "identifier": "DUB-RAN-*",
    "objectType": "cell_site",
    "domain": "NETWORK_DOMAIN_RAN"
  }]
}
```

**Event notification:**
```json
{
  "eventId": "EVT-2026-0042",
  "subject": "TELECOM_EVENT_SUBJECT_INCIDENT",
  "eventTime": "2026-04-02T10:30:00Z",
  "summary": "Critical alarm on DUB-RAN-042",
  "severity": "critical",
  "affectedObjects": [{
    "identifier": "DUB-RAN-042",
    "objectType": "cell_site",
    "domain": "NETWORK_DOMAIN_RAN"
  }]
}
```

## 7. Profile 3: Negotiation-T

The Negotiation-T profile enables multi-round negotiation between task requester and executor.

### 7.1 Negotiation Envelope

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `negotiationType` | NegotiationType | **MUST** | TARGET, FEASIBILITY, or INFORMATION |
| `targetNegotiation` | TargetNegotiation | — | Goal clarification (oneof) |
| `feasibilityNegotiation` | FeasibilityNegotiation | — | Capability assessment (oneof) |
| `informationNegotiation` | InformationNegotiation | — | Data supplement (oneof) |

Exactly one of the three negotiation payloads MUST be present, matching `negotiationType`.

### 7.2 TargetNegotiation

| Field | Type | Description |
|-------|------|-------------|
| `objectiveConfirmation` | string | Request for goal clarification |
| `originalObjective` | string | Original goal as stated |
| `objectiveRecognition` | string | Executor's understanding |
| `followUpInformation` | string | Supplementary questions |

### 7.3 FeasibilityNegotiation

| Field | Type | Description |
|-------|------|-------------|
| `feasibilityConfirmation` | string | Feasibility assessment request |
| `taskInformation` | string | Task requirements |
| `constraints` | string | Execution constraints |
| `outputFormat` | string | Expected response format |

### 7.4 InformationNegotiation

| Field | Type | Description |
|-------|------|-------------|
| `informationSupplementRequest` | string | Data request |
| `requiredInformationItems` | string[] | Specific items needed |
| `outputFormatSpecification` | string | Expected data format |
| `dataReturnConfirmation` | string | Confirmation of data availability |
| `dataRequestRejection` | string | Rejection of data request |
| `reasonForRejection` | string | Rejection rationale |
| `alternativeSolutionProposal` | string | Alternative approach |

### 7.5 Wire Format Example

```json
{
  "negotiationType": "NEGOTIATION_TYPE_TARGET",
  "targetNegotiation": {
    "objectiveConfirmation": "Please confirm the diagnosis scope",
    "originalObjective": "Diagnose fault on DUB-RAN-042",
    "objectiveRecognition": "Fault diagnosis on cell site DUB-RAN-042",
    "followUpInformation": "Should I also check neighboring sites?"
  }
}
```

## 8. Common Enumerations

### NetworkDomain
`NETWORK_DOMAIN_RAN` | `NETWORK_DOMAIN_TRANSPORT` | `NETWORK_DOMAIN_CORE` | `NETWORK_DOMAIN_IP`

### NetworkLayer
`NETWORK_LAYER_BUSINESS` | `NETWORK_LAYER_SERVICE` | `NETWORK_LAYER_NETWORK`

### TaskPriority
`TASK_PRIORITY_HIGH` | `TASK_PRIORITY_MEDIUM` | `TASK_PRIORITY_LOW`

### InteractionMode
`INTERACTION_MODE_NATURAL_LANGUAGE` | `INTERACTION_MODE_STRUCTURED` | `INTERACTION_MODE_HYBRID`

### CollaborationPattern (IG1251E)
`COLLABORATION_PATTERN_HIERARCHICAL` | `COLLABORATION_PATTERN_FEDERATED` | `COLLABORATION_PATTERN_PEER_TO_PEER` | `COLLABORATION_PATTERN_EVENT_DRIVEN` | `COLLABORATION_PATTERN_AUCTION`

## 9. TelecomAgentProfile

Carried in Agent Card metadata to describe telecom-specific agent capabilities.

| Field | Type | Description |
|-------|------|-------------|
| `managementDomains` | NetworkDomain[] | Network domains managed |
| `networkLayer` | NetworkLayer | Operating layer |
| `vendor` | string | Equipment vendor |
| `supportedPatterns` | CollaborationPattern[] | IG1251E patterns |
| `etomProcesses` | string[] | eTOM alignment |
| `managementFunctions3gpp` | string[] | 3GPP management functions |
| `additionalAttributes` | object | Extra attributes |

## 10. Serialization

All wire format payloads follow ProtoJSON conventions per [ADR-001](https://github.com/a2aproject/A2A/blob/main/adrs/adr-001-protojson-serialization.md):

- Field names: `lowerCamelCase`
- Enum values: `SCREAMING_SNAKE_CASE`
- Timestamps: RFC 3339 format
- Unset optional fields: omitted (not null)
- Default enum values (`_UNSPECIFIED`): omitted

## 11. Security Considerations

- All extension data MUST be validated as untrusted input
- Extension methods MUST be subject to the same auth/authz as core A2A
- Sensitive telecom data (network topology, customer data) MUST be protected per operator security policies
- 3GPP intent payloads SHOULD be validated against TS 28.312 schemas
- A future security extension will address task chain traceability and domain boundary security (IG1436 alignment)

## 12. References

- [A2A Protocol Specification](https://a2a-protocol.org/latest/specification/)
- [A2A Extensions Guide](https://github.com/a2aproject/A2A/blob/main/docs/topics/extensions.md)
- [ADR-001: ProtoJSON Serialization](https://github.com/a2aproject/A2A/blob/main/adrs/adr-001-protojson-serialization.md)
- IG1251E — Multi-Agent Architectures v1.1.0
- IG1453 — A2A-T Protocol v2.1.0
- IG1453A — Structured Prompt v1.1.0
- [3GPP TS 28.312](https://www.3gpp.org/DynaReport/28312.htm) — Intent driven management
- [RFC 2119](https://tools.ietf.org/html/rfc2119) — Requirement Levels
