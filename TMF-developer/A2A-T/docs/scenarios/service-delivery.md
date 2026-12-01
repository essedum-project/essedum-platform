# Scenario: End-to-End Private Line Service Delivery

## Overview

Provisioning an end-to-end private line service across multiple network domains. A service orchestrator coordinates transport, IP, and core agents to assess feasibility, allocate resources, and activate the service.

## Agents Involved

| Agent | Domain | Role |
|-------|--------|------|
| **Service Orchestrator** | Cross-domain | Coordinates provisioning |
| **Transport Agent** | Transport | Manages transport path |
| **IP Agent** | IP | Manages IP routing/VPN |
| **Activation Agent** | Cross-domain | Executes activation sequence |

## Flow

```mermaid
sequenceDiagram
    participant S as Service Orchestrator
    participant T as Transport Agent
    participant I as IP Agent
    participant A as Activation Agent

    Note over S: Service order received
    S->>T: Negotiation-T (Feasibility: transport path?)
    T->>S: Feasibility confirmed
    S->>I: Negotiation-T (Feasibility: IP VPN?)
    I->>S: Feasibility confirmed
    S->>T: Task-T (allocate transport resources)
    T->>S: COMPLETED (path allocated)
    S->>I: Task-T (allocate IP resources)
    I->>S: COMPLETED (VPN configured)
    S->>A: Task-T (activate service)
    A->>S: COMPLETED (service active)
```

## Step 1: Service Order Received

The Service Orchestrator receives an order for a 1Gbps private line between Dublin and London.

## Step 2: Feasibility — Transport Domain

```json
{
  "message": {
    "parts": [{
      "text": "Can you provision a 1Gbps transport path Dublin to London?",
      "metadata": {
        "https://github.com/a2a-t/extensions-telecom/negotiation-t/nl/v1": {
          "negotiationType": "NEGOTIATION_TYPE_FEASIBILITY",
          "feasibilityNegotiation": {
            "feasibilityConfirmation": "Assess feasibility of 1Gbps transport path",
            "taskInformation": "Private line: Dublin PoP A to London PoP B, 1Gbps guaranteed bandwidth, 99.99% availability SLA",
            "constraints": "Must be provisioned within 5 business days",
            "outputFormat": "Feasible/not-feasible, available paths, estimated provisioning time"
          }
        }
      }
    }]
  }
}
```

**Transport Agent confirms:**

```json
{
  "negotiationType": "NEGOTIATION_TYPE_FEASIBILITY",
  "feasibilityNegotiation": {
    "feasibilityConfirmation": "FEASIBLE. Two paths available: primary via submarine cable (3 days), backup via terrestrial (4 days). Recommend dual-path for 99.99% SLA.",
    "taskInformation": "Path A: DUB-SUB-01 → LON-SUB-01 (2ms latency). Path B: DUB-TER-01 → LON-TER-01 (5ms latency)."
  }
}
```

## Step 3: Feasibility — IP Domain

Similar feasibility negotiation with the IP Agent for VPN configuration.

## Step 4: Resource Allocation — Transport

```json
{
  "message": {
    "parts": [{
      "text": "Allocate transport resources for private line PL-2026-001",
      "metadata": {
        "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
          "taskDescription": "Allocate dual-path 1Gbps transport between Dublin PoP A and London PoP B for private line PL-2026-001",
          "targetType": "TELECOM_TASK_TYPE_SERVICE_DELIVERY",
          "targetObject": {
            "identifier": "PL-2026-001",
            "objectType": "private_line"
          },
          "environmentalInfo": {
            "domains": ["NETWORK_DOMAIN_TRANSPORT"],
            "networkLayer": "NETWORK_LAYER_SERVICE"
          },
          "constraints": {
            "priority": "TASK_PRIORITY_HIGH",
            "timeLimit": "P3D"
          }
        }
      }
    }]
  }
}
```

## Step 5: Resource Allocation — IP

Similar Task-T request to IP Agent for VPN tunnel configuration.

## Step 6: Service Activation

```json
{
  "message": {
    "parts": [{
      "text": "Activate private line service PL-2026-001",
      "metadata": {
        "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
          "taskDescription": "Execute end-to-end activation sequence for private line PL-2026-001. Transport and IP resources pre-allocated.",
          "targetType": "TELECOM_TASK_TYPE_SERVICE_DELIVERY",
          "targetObject": {
            "identifier": "PL-2026-001",
            "objectType": "private_line"
          },
          "environmentalInfo": {
            "domains": ["NETWORK_DOMAIN_TRANSPORT", "NETWORK_DOMAIN_IP", "NETWORK_DOMAIN_CORE"],
            "networkLayer": "NETWORK_LAYER_SERVICE"
          },
          "expectedOutput": {
            "formatDescription": "Activation status, end-to-end test results, handoff confirmation"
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
| 2 | Negotiation-T (Feasibility) | Transport path feasibility |
| 3 | Negotiation-T (Feasibility) | IP VPN feasibility |
| 4 | Task-T | Transport resource allocation |
| 5 | Task-T | IP resource allocation |
| 6 | Task-T | End-to-end service activation |

## Cross-Domain Coordination

This scenario demonstrates the use of `NetworkDomain` enum (`TRANSPORT`, `IP`, `CORE`) and `NetworkLayer` (`SERVICE`) to coordinate across multiple network domains, with the Service Orchestrator using the **Hierarchical** collaboration pattern from IG1251E.
