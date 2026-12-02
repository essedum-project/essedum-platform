# Scenario: Fault-Triggered Energy Saving

## Overview

An energy optimization agent subscribes to fault events. When a fault causes traffic rerouting, underloaded cells become candidates for energy saving. This scenario demonstrates Event-T triggering Task-T.

## Agents Involved

| Agent | Domain | Role |
|-------|--------|------|
| **Energy Agent** | Cross-domain | Monitors faults, optimizes energy |
| **Fault Agent** | RAN | Detects and reports faults |
| **RAN Agent** | RAN | Executes cell energy actions |

## Flow

```mermaid
sequenceDiagram
    participant E as Energy Agent
    participant F as Fault Agent
    participant R as RAN Agent

    E->>F: SendMessage + Event-T (subscribe to faults)
    F->>E: Response (subscription ACTIVE)
    Note over F: Fault detected on DUB-RAN-042
    F->>E: Push notification + TelecomEvent
    E->>E: Evaluate energy impact
    E->>R: SendMessage + Task-T (energy optimization)
    R->>E: Response (COMPLETED)
```

## Step 1: Energy Agent Subscribes to Fault Events

```http
POST /message:send HTTP/1.1
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/event-t/nl/v1
```

```json
{
  "message": {
    "parts": [{
      "text": "Subscribe to RAN fault events in Dublin region",
      "metadata": {
        "https://github.com/a2a-t/extensions-telecom/event-t/nl/v1": {
          "subscriptionInstructions": "Notify on all RAN faults causing traffic rerouting in Dublin",
          "eventSubject": "TELECOM_EVENT_SUBJECT_INCIDENT",
          "notificationConditions": [{
            "parameter": "severity",
            "threshold": ">= major",
            "description": "Major faults that may cause traffic rerouting"
          }],
          "associatedObjects": [{
            "identifier": "DUB-RAN-*",
            "objectType": "cell_site",
            "domain": "NETWORK_DOMAIN_RAN"
          }],
          "reportingFormat": "application/json"
        }
      }
    }]
  }
}
```

## Step 2: Fault Detected — Event Notification

The Fault Agent detects a fault and sends a `TelecomEvent` notification:

```json
{
  "eventId": "EVT-2026-0099",
  "subject": "TELECOM_EVENT_SUBJECT_INCIDENT",
  "eventTime": "2026-04-02T14:30:00Z",
  "summary": "Major fault on DUB-RAN-042 - traffic rerouted to DUB-RAN-041 and DUB-RAN-043",
  "severity": "major",
  "affectedObjects": [
    {"identifier": "DUB-RAN-042", "objectType": "cell_site", "domain": "NETWORK_DOMAIN_RAN"}
  ],
  "eventData": {
    "trafficRerouted": true,
    "rerouted_to": ["DUB-RAN-041", "DUB-RAN-043"],
    "estimated_duration": "PT4H"
  },
  "subscriptionId": "sub-energy-001"
}
```

## Step 3: Energy Agent Evaluates Impact

The Energy Agent determines that DUB-RAN-042 is now offline and carrying no traffic — it's a candidate for deep sleep mode to save energy during the outage.

## Step 4: Energy Agent Sends Optimization Task

```http
POST /message:send HTTP/1.1
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/task-t/nl/v1
```

```json
{
  "message": {
    "parts": [{
      "text": "Put DUB-RAN-042 into deep sleep mode during fault repair",
      "metadata": {
        "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
          "taskDescription": "Enable deep sleep mode on DUB-RAN-042 to save energy while fault INC-2026-001234 is being repaired. Traffic already rerouted to DUB-RAN-041/043.",
          "targetType": "TELECOM_TASK_TYPE_ENERGY_EFFICIENCY",
          "targetObject": {
            "identifier": "DUB-RAN-042",
            "objectType": "cell_site"
          },
          "environmentalInfo": {
            "eventTime": "2026-04-02T14:35:00Z",
            "domains": ["NETWORK_DOMAIN_RAN"],
            "relatedAgents": ["fault-agent-001"]
          },
          "constraints": {
            "priority": "TASK_PRIORITY_MEDIUM",
            "timeLimit": "PT4H"
          },
          "expectedOutput": {
            "formatDescription": "Energy savings estimate and wake-up trigger conditions"
          }
        }
      }
    }]
  }
}
```

## Step 5: RAN Agent Executes and Reports

The RAN Agent puts the cell into deep sleep and confirms energy savings.

## Profiles Used

| Step | Profile | Purpose |
|------|---------|---------|
| 1 | Event-T | Subscribe to fault events |
| 2 | Event-T | Fault event notification |
| 4 | Task-T | Energy optimization task |

This scenario demonstrates **Event-T triggering Task-T** — a reactive pattern where events drive optimization actions.
