# Scenario: Customer Complaint Resolution

## Overview

A customer files a complaint about service quality. Agents collaborate using all three A2A-T profiles to diagnose the issue, negotiate resolution scope, gather data, and respond to the customer.

## Agents Involved

| Agent | Role |
|-------|------|
| **Complaint Agent** | Receives complaint, coordinates resolution |
| **Network Diagnosis Agent** | Diagnoses network-related issues |
| **SLA Agent** | Assesses SLA compliance |

## Flow

```mermaid
sequenceDiagram
    participant C as Complaint Agent
    participant N as Network Diagnosis Agent
    participant S as SLA Agent

    Note over C: Complaint received
    C->>N: SendMessage + Task-T (diagnose)
    N->>C: Negotiation-T (Target: clarify scope)
    C->>N: Negotiation-T (confirm scope)
    N->>C: Negotiation-T (Feasibility: can handle?)
    C->>N: Negotiation-T (confirmed)
    N->>S: Negotiation-T (Information: need SLA data)
    S->>N: Negotiation-T (provide SLA data)
    N->>C: Task-T (COMPLETED: diagnosis + recommendation)
```

## Step 1: Complaint Received — Task-T Diagnosis Request

```json
{
  "message": {
    "parts": [{
      "text": "Customer reports poor voice quality on mobile service",
      "metadata": {
        "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
          "taskDescription": "Diagnose customer complaint COMP-2026-789: poor voice quality reported in Dublin South area since 2026-04-01",
          "targetType": "TELECOM_TASK_TYPE_COMPLAINT_HANDLING",
          "targetObject": {
            "identifier": "COMP-2026-789",
            "objectType": "complaint_ticket"
          },
          "constraints": {
            "priority": "TASK_PRIORITY_HIGH",
            "timeLimit": "PT4H"
          }
        }
      }
    }]
  }
}
```

## Step 2: Target Negotiation — Clarify Complaint Scope

The Network Diagnosis Agent needs to clarify what "poor voice quality" means:

```json
{
  "negotiationType": "NEGOTIATION_TYPE_TARGET",
  "targetNegotiation": {
    "objectiveConfirmation": "Please clarify the scope of this complaint",
    "originalObjective": "Diagnose poor voice quality in Dublin South",
    "objectiveRecognition": "I understand the customer is experiencing voice quality degradation",
    "followUpInformation": "Is this affecting VoLTE, CS fallback, or both? What is the customer's device and plan?"
  }
}
```

The Complaint Agent responds with clarification: "VoLTE only, iPhone 15, premium plan."

## Step 3: Feasibility Negotiation

```json
{
  "negotiationType": "NEGOTIATION_TYPE_FEASIBILITY",
  "feasibilityNegotiation": {
    "feasibilityConfirmation": "I can diagnose VoLTE quality issues in Dublin South",
    "taskInformation": "Will analyze RAN KPIs, VoLTE call traces, and QoS metrics for the affected cell cluster",
    "constraints": "Need access to call trace logs for the last 48 hours",
    "outputFormat": "Root cause with SLA impact assessment"
  }
}
```

## Step 4: Information Negotiation — Request SLA Data

The Network Diagnosis Agent needs SLA data from the SLA Agent:

```json
{
  "negotiationType": "NEGOTIATION_TYPE_INFORMATION",
  "informationNegotiation": {
    "informationSupplementRequest": "Need SLA parameters for complaint COMP-2026-789",
    "requiredInformationItems": [
      "Customer SLA tier and voice quality commitments",
      "Historical SLA compliance for this customer (last 30 days)",
      "Penalty thresholds for voice quality SLA breaches"
    ],
    "outputFormatSpecification": "JSON with SLA metrics and compliance percentages"
  }
}
```

The SLA Agent provides the data:

```json
{
  "negotiationType": "NEGOTIATION_TYPE_INFORMATION",
  "informationNegotiation": {
    "dataReturnConfirmation": "Providing all requested SLA data",
    "requiredInformationItems": [
      "Premium tier: MOS >= 3.8, call drop rate < 0.5%",
      "Last 30 days: MOS avg 3.2 (BELOW SLA), call drop 1.2% (ABOVE SLA)",
      "Penalty: 10% credit per month below SLA"
    ]
  }
}
```

## Step 5: Diagnosis Complete

The Network Diagnosis Agent completes the analysis and returns results via Task-T:

```json
{
  "task": {
    "status": {"state": "TASK_STATE_COMPLETED"},
    "artifacts": [{
      "parts": [{
        "text": "Root cause: Cell DUB-RAN-South-07 has a misconfigured VoLTE QCI priority setting causing codec downgrade during peak hours. SLA has been breached for 18 of the last 30 days. Recommended fix: correct QCI mapping and issue 10% credit.",
        "metadata": {
          "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
            "taskDescription": "Diagnosis complete for COMP-2026-789",
            "targetType": "TELECOM_TASK_TYPE_COMPLAINT_HANDLING"
          }
        }
      }]
    }]
  }
}
```

## Profiles Used

| Step | Profile | Negotiation Type | Purpose |
|------|---------|-----------------|---------|
| 1 | Task-T | — | Diagnosis request |
| 2 | Negotiation-T | Target | Clarify complaint scope |
| 3 | Negotiation-T | Feasibility | Confirm diagnosis capability |
| 4 | Negotiation-T | Information | Request/provide SLA data |
| 5 | Task-T | — | Return diagnosis results |

This scenario demonstrates **all three negotiation types** in a single workflow and shows how Task-T and Negotiation-T interleave within the A2A task lifecycle.
