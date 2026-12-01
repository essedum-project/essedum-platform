# Scenario: Cross-Domain Fault Management

## Overview

A fault occurs in the transport domain affecting a RAN service. Multiple agents collaborate across domains to diagnose and repair the fault using A2A-T Task-T and Negotiation-T profiles.

## Agents Involved

| Agent | Domain | Role |
|-------|--------|------|
| **Orchestrator** | Cross-domain | Receives fault alarm, coordinates response |
| **RAN Agent** | RAN | Manages wireless network elements |
| **Transport Agent** | Transport | Manages transport/backhaul network |

## Step-by-Step Flow

```mermaid
sequenceDiagram
    participant O as Orchestrator
    participant R as RAN Agent
    participant T as Transport Agent

    Note over O: Fault alarm received
    O->>R: SendMessage + Task-T (fault diagnosis)
    R->>O: Response (INPUT_REQUIRED + Negotiation-T)
    O->>R: SendMessage (clarification)
    R->>O: Response (WORKING)
    R->>T: SendMessage + Task-T (transport check)
    T->>R: Response (transport correlation)
    R->>O: Response (COMPLETED + root cause)
    O->>T: SendMessage + Task-T (repair)
    T->>O: Response (COMPLETED + repair result)
```

## Step 1: Orchestrator Receives Fault Alarm

The Orchestrator detects a fault alarm and sends a Task-T diagnosis request to the RAN Agent.

**Request: `POST /message:send` to RAN Agent**

```http
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/task-t/nl/v1
```

```json
{
  "message": {
    "messageId": "msg-001",
    "role": "ROLE_USER",
    "parts": [{
      "text": "Diagnose fault INC-2026-001234 on cell site DUB-RAN-042",
      "metadata": {
        "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
          "taskDescription": "Diagnose fault INC-2026-001234 on cell site DUB-RAN-042",
          "targetType": "TELECOM_TASK_TYPE_FAULT_MANAGEMENT",
          "targetObject": {
            "identifier": "INC-2026-001234",
            "objectType": "incident",
            "description": "Cell site DUB-RAN-042 reporting degraded signal"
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
      }
    }],
    "extensions": ["https://github.com/a2a-t/extensions-telecom/task-t/nl/v1"]
  }
}
```

**Response:**

```json
{
  "task": {
    "id": "task-diag-001",
    "contextId": "ctx-fault-001",
    "status": {"state": "TASK_STATE_WORKING", "timestamp": "2026-04-02T10:15:01Z"}
  }
}
```

## Step 2: RAN Agent Requests Clarification (Negotiation-T)

The RAN Agent needs to know if neighboring sites should be included. It uses Information negotiation.

**Request: `POST /message:send` (RAN Agent → Orchestrator)**

```http
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/negotiation-t/nl/v1
```

```json
{
  "message": {
    "messageId": "msg-002",
    "role": "ROLE_AGENT",
    "taskId": "task-diag-001",
    "parts": [{
      "text": "I need additional data to complete the diagnosis",
      "metadata": {
        "https://github.com/a2a-t/extensions-telecom/negotiation-t/nl/v1": {
          "negotiationType": "NEGOTIATION_TYPE_INFORMATION",
          "informationNegotiation": {
            "informationSupplementRequest": "Need neighboring site data for correlation",
            "requiredInformationItems": [
              "DUB-RAN-041 alarm history (last 24h)",
              "DUB-RAN-043 alarm history (last 24h)",
              "Transport link status for DUB-RAN-042 backhaul"
            ],
            "outputFormatSpecification": "JSON with alarm ID, timestamp, severity"
          }
        }
      }
    }],
    "extensions": ["https://github.com/a2a-t/extensions-telecom/negotiation-t/nl/v1"]
  }
}
```

The task enters `TASK_STATE_INPUT_REQUIRED`.

## Step 3: Orchestrator Provides Information

```json
{
  "message": {
    "messageId": "msg-003",
    "role": "ROLE_USER",
    "taskId": "task-diag-001",
    "parts": [{
      "text": "Here is the requested data",
      "metadata": {
        "https://github.com/a2a-t/extensions-telecom/negotiation-t/nl/v1": {
          "negotiationType": "NEGOTIATION_TYPE_INFORMATION",
          "informationNegotiation": {
            "dataReturnConfirmation": "Providing all requested data",
            "requiredInformationItems": [
              "DUB-RAN-041: No alarms in last 24h",
              "DUB-RAN-043: Minor alarm at 10:10Z (cleared)",
              "Transport link DUB-TRN-042: Link flap detected at 10:14Z"
            ]
          }
        }
      }
    }]
  }
}
```

## Step 4: Cross-Domain Correlation

The RAN Agent discovers the transport link flap and sends a Task-T request to the Transport Agent.

**Request: `POST /message:send` (RAN Agent → Transport Agent)**

```json
{
  "message": {
    "messageId": "msg-004",
    "role": "ROLE_USER",
    "parts": [{
      "text": "Check transport link DUB-TRN-042 for fault correlation",
      "metadata": {
        "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
          "taskDescription": "Investigate transport link DUB-TRN-042 flap at 10:14Z for correlation with RAN fault INC-2026-001234",
          "targetType": "TELECOM_TASK_TYPE_FAULT_MANAGEMENT",
          "targetObject": {
            "identifier": "DUB-TRN-042",
            "objectType": "transport_link"
          },
          "environmentalInfo": {
            "eventTime": "2026-04-02T10:14:00Z",
            "domains": ["NETWORK_DOMAIN_TRANSPORT"],
            "networkLayer": "NETWORK_LAYER_NETWORK"
          }
        }
      }
    }]
  }
}
```

**Transport Agent Response (COMPLETED):**

```json
{
  "task": {
    "id": "task-trn-001",
    "status": {"state": "TASK_STATE_COMPLETED"},
    "artifacts": [{
      "artifactId": "art-001",
      "parts": [{
        "text": "Transport link DUB-TRN-042 experienced a 30-second flap at 10:14Z caused by a fiber micro-bend on span DUB-FIB-042-A. The flap caused packet loss affecting RAN backhaul traffic to cell site DUB-RAN-042.",
        "metadata": {
          "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
            "taskDescription": "Root cause: fiber micro-bend on DUB-FIB-042-A",
            "targetType": "TELECOM_TASK_TYPE_FAULT_MANAGEMENT"
          }
        }
      }]
    }]
  }
}
```

## Step 5: Diagnosis Complete

The RAN Agent correlates findings and reports back to the Orchestrator with the completed diagnosis.

## Step 6: Orchestrator Dispatches Repair

The Orchestrator sends a repair task to the Transport Agent:

```json
{
  "message": {
    "parts": [{
      "text": "Repair fiber micro-bend on span DUB-FIB-042-A",
      "metadata": {
        "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
          "taskDescription": "Repair fiber micro-bend on span DUB-FIB-042-A",
          "targetType": "TELECOM_TASK_TYPE_FAULT_REPAIR",
          "targetObject": {
            "identifier": "DUB-FIB-042-A",
            "objectType": "fiber_span"
          },
          "constraints": {
            "priority": "TASK_PRIORITY_HIGH"
          }
        }
      }
    }]
  }
}
```

## Profiles Used

| Step | Profile | Purpose |
|------|---------|---------|
| 1 | Task-T | Fault diagnosis request |
| 2 | Negotiation-T (Information) | Request additional data |
| 3 | Negotiation-T (Information) | Provide requested data |
| 4 | Task-T | Cross-domain transport check |
| 5 | Task-T | Diagnosis result |
| 6 | Task-T | Repair dispatch |

## IG1251E Collaboration Pattern

This scenario demonstrates the **Hierarchical** collaboration pattern: the Orchestrator coordinates domain-specific agents (RAN, Transport) that operate autonomously within their domains.
