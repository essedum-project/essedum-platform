# Process — Bts0447FaultResolution@1.0.0

> Canonical, agent-neutral process graph. Generated from BPMN —
> do not hand-edit. Per-agent slices and the Token Authority
> allowlist are derived from the same source.

## Metadata

| field | value |
| --- | --- |
| processId | Bts0447FaultResolution |
| version | 1.0.0 |
| entryNode | StartEvent_Fault |
| terminalNodes | EndEvent_Escalated, EndEvent_Closed |
| bpmnSource | `BTS-0447_Fault_Resolution.bpmn` |

## Lanes

| id | name | role | count | owned nodes |
| --- | --- | --- | --- | --- |
| Lane_RAN | ran-agent | agent | 3 | Task_RANEval, Task_RANReplan, BE_RANError |
| Lane_IP | ip-transport-agent | agent | 3 | Task_IPEval, Task_IPReroute, BE_IPError |
| Lane_Fiber | fiber-agent | agent | 3 | Task_FiberEval, Task_FiberReconnect, BE_FiberError |
| Lane_Orchestrator | main-orchestrator-agent | agent | 15 | Task_QueryKG, Task_RecognizeNormalize, Task_Disambiguate, Task_CompareOutcomes, Task_ValidateRestoration, Task_ReportResolution, Task_HumanApproval, Event_RepairTimeout, Event_RepairCompleted, GW_DomainClear, GW_HighRisk, GW_SelectRepair, GW_ForkFeasibility, GW_JoinFeasibility, GW_WaitRepairResult |
| Lane_FMS | incident-mgmt-system | agent | 5 | Task_CloseTicket, CallActivity_Escalate, StartEvent_Fault, EndEvent_Escalated, EndEvent_Closed |

## Edges

Autonomy:  `free` — orchestrator may skip / reorder; 
`managed` — must be observably traversed (Token Authority enforced). 
Cross-lane edges are always `managed`.

```mermaid
flowchart TB
    StartEvent_Fault([StartEvent_Fault])
    Task_RecognizeNormalize["Task_RecognizeNormalize"]
    Task_QueryKG["Task_QueryKG"]
    GW_DomainClear{"GW_DomainClear"}
    Task_Disambiguate["Task_Disambiguate"]
    GW_ForkFeasibility{"GW_ForkFeasibility"}
    Task_FiberEval["Task_FiberEval"]
    Task_IPEval["Task_IPEval"]
    Task_RANEval["Task_RANEval"]
    GW_JoinFeasibility{"GW_JoinFeasibility"}
    Task_CompareOutcomes["Task_CompareOutcomes"]
    GW_HighRisk{"GW_HighRisk"}
    Task_HumanApproval["Task_HumanApproval"]
    GW_SelectRepair{"GW_SelectRepair"}
    Task_FiberReconnect["Task_FiberReconnect"]
    Task_IPReroute["Task_IPReroute"]
    Task_RANReplan["Task_RANReplan"]
    GW_WaitRepairResult{"GW_WaitRepairResult"}
    Event_RepairCompleted(["Event_RepairCompleted"])
    Event_RepairTimeout(["Event_RepairTimeout"])
    Task_ValidateRestoration["Task_ValidateRestoration"]
    Task_ReportResolution["Task_ReportResolution"]
    Task_CloseTicket["Task_CloseTicket"]
    CallActivity_Escalate["CallActivity_Escalate"]
    EndEvent_Closed([EndEvent_Closed])
    EndEvent_Escalated([EndEvent_Escalated])
    BE_FiberError(["BE_FiberError"])
    BE_IPError(["BE_IPError"])
    BE_RANError(["BE_RANError"])

    StartEvent_Fault --> Task_RecognizeNormalize
    Task_RecognizeNormalize --> Task_QueryKG
    Task_QueryKG --> GW_DomainClear
    GW_DomainClear -->|"SF_DomainNo<br/>default"| Task_Disambiguate
    Task_Disambiguate --> GW_DomainClear
    GW_DomainClear -->|"SF_DomainYes<br/>#Previous != null"| GW_ForkFeasibility
    GW_ForkFeasibility --> Task_FiberEval
    GW_ForkFeasibility --> Task_IPEval
    GW_ForkFeasibility --> Task_RANEval
    Task_FiberEval --> GW_JoinFeasibility
    Task_IPEval --> GW_JoinFeasibility
    Task_RANEval --> GW_JoinFeasibility
    GW_JoinFeasibility --> Task_CompareOutcomes
    Task_CompareOutcomes --> GW_HighRisk
    GW_HighRisk -->|"SF_RiskYes<br/>riskLevel in medium/high"| Task_HumanApproval
    GW_HighRisk -->|"SF_RiskNo<br/>default"| GW_SelectRepair
    Task_HumanApproval --> GW_SelectRepair
    GW_SelectRepair -->|"SF_SelectFiber<br/>default"| Task_FiberReconnect
    GW_SelectRepair -->|"SF_SelectIP<br/>selectedAgent == ip-transport-agent"| Task_IPReroute
    GW_SelectRepair -->|"SF_SelectRAN<br/>selectedAgent == ran-agent"| Task_RANReplan
    Task_FiberReconnect --> GW_WaitRepairResult
    Task_IPReroute --> GW_WaitRepairResult
    Task_RANReplan --> GW_WaitRepairResult
    GW_WaitRepairResult --> Event_RepairCompleted
    GW_WaitRepairResult --> Event_RepairTimeout
    Event_RepairCompleted --> Task_ValidateRestoration
    Event_RepairTimeout --> CallActivity_Escalate
    Task_ValidateRestoration --> Task_ReportResolution
    Task_ReportResolution --> Task_CloseTicket
    Task_CloseTicket --> EndEvent_Closed
    BE_FiberError --> CallActivity_Escalate
    BE_IPError --> CallActivity_Escalate
    BE_RANError --> CallActivity_Escalate
    CallActivity_Escalate --> EndEvent_Escalated
```

| edgeId | source | target | label | guard | default | autonomy |
| --- | --- | --- | --- | --- | --- | --- |
| E_StartEvent_Fault_RecognizeNormalize | StartEvent_Fault | Task_RecognizeNormalize | — | — | false | managed |
| E_RecognizeNormalize_QueryKG | Task_RecognizeNormalize | Task_QueryKG | — | — | false | free |
| E_QueryKG_GW_DomainClear | Task_QueryKG | GW_DomainClear | — | — | false | free |
| E_GW_DomainClear_Disambiguate | GW_DomainClear | Task_Disambiguate | — | — | true | free |
| E_Disambiguate_GW_DomainClear | Task_Disambiguate | GW_DomainClear | — | — | false | free |
| E_GW_DomainClear_GW_ForkFeasibility | GW_DomainClear | GW_ForkFeasibility | — | `#Previous != null` | false | free |
| E_GW_ForkFeasibility_FiberEval | GW_ForkFeasibility | Task_FiberEval | — | — | false | managed |
| E_GW_ForkFeasibility_IPEval | GW_ForkFeasibility | Task_IPEval | — | — | false | managed |
| E_GW_ForkFeasibility_RANEval | GW_ForkFeasibility | Task_RANEval | — | — | false | managed |
| E_FiberEval_GW_JoinFeasibility | Task_FiberEval | GW_JoinFeasibility | — | — | false | managed |
| E_IPEval_GW_JoinFeasibility | Task_IPEval | GW_JoinFeasibility | — | — | false | managed |
| E_RANEval_GW_JoinFeasibility | Task_RANEval | GW_JoinFeasibility | — | — | false | managed |
| E_GW_JoinFeasibility_CompareOutcomes | GW_JoinFeasibility | Task_CompareOutcomes | — | — | false | free |
| E_CompareOutcomes_GW_HighRisk | Task_CompareOutcomes | GW_HighRisk | — | — | false | free |
| E_GW_HighRisk_HumanApproval | GW_HighRisk | Task_HumanApproval | — | `$.executionOrder.riskLevel == 'medium' || $.executionOrder.riskLevel == 'high'` | false | free |
| E_GW_HighRisk_GW_SelectRepair | GW_HighRisk | GW_SelectRepair | — | — | true | free |
| E_HumanApproval_GW_SelectRepair | Task_HumanApproval | GW_SelectRepair | — | — | false | free |
| E_GW_SelectRepair_FiberReconnect | GW_SelectRepair | Task_FiberReconnect | — | — | true | managed |
| E_GW_SelectRepair_IPReroute | GW_SelectRepair | Task_IPReroute | — | `$.executionOrder.selectedAgent == 'ip-transport-agent'` | false | managed |
| E_GW_SelectRepair_RANReplan | GW_SelectRepair | Task_RANReplan | — | `$.executionOrder.selectedAgent == 'ran-agent'` | false | managed |
| E_FiberReconnect_GW_WaitRepairResult | Task_FiberReconnect | GW_WaitRepairResult | — | — | false | managed |
| E_IPReroute_GW_WaitRepairResult | Task_IPReroute | GW_WaitRepairResult | — | — | false | managed |
| E_RANReplan_GW_WaitRepairResult | Task_RANReplan | GW_WaitRepairResult | — | — | false | managed |
| E_GW_WaitRepairResult_Event_RepairCompleted | GW_WaitRepairResult | Event_RepairCompleted | — | — | false | free |
| E_GW_WaitRepairResult_Event_RepairTimeout | GW_WaitRepairResult | Event_RepairTimeout | — | — | false | free |
| E_Event_RepairCompleted_ValidateRestoration | Event_RepairCompleted | Task_ValidateRestoration | — | — | false | free |
| E_Event_RepairTimeout_CallActivity_Escalate | Event_RepairTimeout | CallActivity_Escalate | — | — | false | managed |
| E_ValidateRestoration_ReportResolution | Task_ValidateRestoration | Task_ReportResolution | — | — | false | free |
| E_ReportResolution_CloseTicket | Task_ReportResolution | Task_CloseTicket | — | — | false | managed |
| E_CloseTicket_EndEvent_Closed | Task_CloseTicket | EndEvent_Closed | — | — | false | free |
| E_BE_FiberError_CallActivity_Escalate | BE_FiberError | CallActivity_Escalate | — | — | false | managed |
| E_BE_IPError_CallActivity_Escalate | BE_IPError | CallActivity_Escalate | — | — | false | managed |
| E_BE_RANError_CallActivity_Escalate | BE_RANError | CallActivity_Escalate | — | — | false | managed |
| E_CallActivity_Escalate_EndEvent_Escalated | CallActivity_Escalate | EndEvent_Escalated | — | — | false | free |

## Tasks

**Cumulative DSR chain.** `requires` lists every DSR produced
anywhere upstream of this task. Token Authority validates this
set on dispatch — the agent must present *all* upstream DSRs in
its `evidenceChain` to receive a token. The set grows as you go
down the flow.

DORs are informational pass-through and are **not** part of the
token contract; they appear in the `## Evidence types` section
below for completeness only.

Notation: `Type ←ProducerNode` — which upstream task originated
each DSR.

| nodeId | type | lane | name | templateId | requires | produces |
| --- | --- | --- | --- | --- | --- | --- |
| Task_QueryKG | task | main-orchestrator-agent | Query KG Context | — | — | — |
| Task_RecognizeNormalize | task | main-orchestrator-agent | Recognize and Normalize | — | — | — |
| Task_Disambiguate | task | main-orchestrator-agent | Disambiguate Backhaul or Radio | — | — | — |
| Task_CompareOutcomes | task | main-orchestrator-agent | Compare Outcomes | — | **FeasibilityEvaluation** ←Task_FiberEval, **FeasibilityEvaluation** ←Task_IPEval, **FeasibilityEvaluation** ←Task_RANEval | — |
| Task_ValidateRestoration | task | main-orchestrator-agent | Validate on Digital Twin | — | **ApprovalDecision** ←Task_HumanApproval, **FeasibilityEvaluation** ←Task_FiberEval, **FeasibilityEvaluation** ←Task_IPEval, **FeasibilityEvaluation** ←Task_RANEval | **StateAssessment** |
| Task_ReportResolution | task | main-orchestrator-agent | Report Resolution | — | **ApprovalDecision** ←Task_HumanApproval, **FeasibilityEvaluation** ←Task_FiberEval, **FeasibilityEvaluation** ←Task_IPEval, **FeasibilityEvaluation** ←Task_RANEval, **StateAssessment** ←Task_ValidateRestoration | — |
| Task_CloseTicket | task | incident-mgmt-system | Close Ticket | — | **ApprovalDecision** ←Task_HumanApproval, **FeasibilityEvaluation** ←Task_FiberEval, **FeasibilityEvaluation** ←Task_IPEval, **FeasibilityEvaluation** ←Task_RANEval, **StateAssessment** ←Task_ValidateRestoration | — |
| Task_FiberEval | serviceTask  ⚙ A2A | fiber-agent | fiber_feasibility_eval | fiber_feasibility_eval | — | **FeasibilityEvaluation** |
| Task_FiberReconnect | serviceTask  ⚙ A2A | fiber-agent | fiber_reconnect_execute | fiber_reconnect_execute | **ApprovalDecision** ←Task_HumanApproval, **FeasibilityEvaluation** ←Task_FiberEval, **FeasibilityEvaluation** ←Task_IPEval, **FeasibilityEvaluation** ←Task_RANEval | — |
| Task_IPEval | serviceTask  ⚙ A2A | ip-transport-agent | ip_feasibility_eval | ip_feasibility_eval | — | **FeasibilityEvaluation** |
| Task_IPReroute | serviceTask  ⚙ A2A | ip-transport-agent | ip_reroute_execute | ip_reroute_execute | **ApprovalDecision** ←Task_HumanApproval, **FeasibilityEvaluation** ←Task_FiberEval, **FeasibilityEvaluation** ←Task_IPEval, **FeasibilityEvaluation** ←Task_RANEval | — |
| Task_RANEval | serviceTask  ⚙ A2A | ran-agent | ran_feasibility_eval | ran_feasibility_eval | — | **FeasibilityEvaluation** |
| Task_RANReplan | serviceTask  ⚙ A2A | ran-agent | ran_replan_execute | ran_replan_execute | **ApprovalDecision** ←Task_HumanApproval, **FeasibilityEvaluation** ←Task_FiberEval, **FeasibilityEvaluation** ←Task_IPEval, **FeasibilityEvaluation** ←Task_RANEval | — |
| Task_HumanApproval | manualTask  ✋ human | main-orchestrator-agent | NOC Approval Required | — | **FeasibilityEvaluation** ←Task_FiberEval, **FeasibilityEvaluation** ←Task_IPEval, **FeasibilityEvaluation** ←Task_RANEval | **ApprovalDecision** |
| CallActivity_Escalate | callActivity | incident-mgmt-system | Escalate (Call Escalation Process) | — | **ApprovalDecision** ←Task_HumanApproval, **FeasibilityEvaluation** ←Task_FiberEval, **FeasibilityEvaluation** ←Task_IPEval, **FeasibilityEvaluation** ←Task_RANEval | — |

## Events

Start / end / intermediate / boundary events with their event
definitions. Boundary events show the task they decorate via
`attachedTo`. Timer events show their ISO 8601 duration.

| nodeId | kind | definition | lane | attachedTo | duration |
| --- | --- | --- | --- | --- | --- |
| StartEvent_Fault | start | none | incident-mgmt-system | — | — |
| EndEvent_Escalated | end | none | incident-mgmt-system | — | — |
| EndEvent_Closed | end | none | incident-mgmt-system | — | — |
| Event_RepairTimeout | intermediate-catch | timer | main-orchestrator-agent | — | 600000 |
| Event_RepairCompleted | intermediate-catch | message | main-orchestrator-agent | — | — |
| BE_FiberError | boundary | error | fiber-agent | Task_FiberReconnect | — |
| BE_IPError | boundary | error | ip-transport-agent | Task_IPReroute | — |
| BE_RANError | boundary | error | ran-agent | Task_RANReplan | — |

## Gateways

Decision atoms — every (gatewayId × branch) pair is an enforceable
policy entry. Branch labels come from the outgoing sequenceFlow
`name` (or id when unnamed).

| gateway | kind | branch | → target | guard | default |
| --- | --- | --- | --- | --- | --- |
| GW_DomainClear | exclusive | SF_DomainNo | Task_Disambiguate | — | true |
| GW_DomainClear | exclusive | SF_DomainYes | GW_ForkFeasibility | `#Previous != null` |  |
| GW_HighRisk | exclusive | SF_RiskYes | Task_HumanApproval | `$.executionOrder.riskLevel == 'medium' || $.executionOrder.riskLevel == 'high'` |  |
| GW_HighRisk | exclusive | SF_RiskNo | GW_SelectRepair | — | true |
| GW_SelectRepair | exclusive | SF_SelectFiber | Task_FiberReconnect | — | true |
| GW_SelectRepair | exclusive | SF_SelectIP | Task_IPReroute | `$.executionOrder.selectedAgent == 'ip-transport-agent'` |  |
| GW_SelectRepair | exclusive | SF_SelectRAN | Task_RANReplan | `$.executionOrder.selectedAgent == 'ran-agent'` |  |
| GW_ForkFeasibility | parallel | SF_ForkToFiber | Task_FiberEval | — |  |
| GW_ForkFeasibility | parallel | SF_ForkToIP | Task_IPEval | — |  |
| GW_ForkFeasibility | parallel | SF_ForkToRAN | Task_RANEval | — |  |
| GW_JoinFeasibility | parallel | SF_JoinToCompare | Task_CompareOutcomes | — |  |
| GW_WaitRepairResult | eventBased | SF_WaitToCompleted | Event_RepairCompleted | — |  |
| GW_WaitRepairResult | eventBased | SF_WaitToTimeout | Event_RepairTimeout | — |  |

## Evidence types

### DSR — enforced, token-bound
Token Authority validates these against the inbound `evidenceChain`
before issuing a downstream token.

| refId | type | produced by | consumed by |
| --- | --- | --- | --- |
| DSR_FeasibilityFiber | FeasibilityEvaluation | Task_FiberEval | Task_FiberEval |
| DSR_FeasibilityIP | FeasibilityEvaluation | Task_IPEval | Task_IPEval |
| DSR_FeasibilityRAN | FeasibilityEvaluation | Task_RANEval | Task_RANEval |
| DSR_StateAssessment | StateAssessment | Task_ValidateRestoration | Task_CompareOutcomes |
| DSR_ApprovalDecision | ApprovalDecision | Task_HumanApproval | — |

### DOR — informational pass-through
Present in the flow for clarity; do **not** gate token issuance.

| refId | type | produced by | consumed by |
| --- | --- | --- | --- |
| DOR_Input | Object | StartEvent_Fault | — |
| DOR_ExecutionOrder | ExecutionOrder | Task_CompareOutcomes | Task_CompareOutcomes |
| DOR_ResolveIncident | ResolveIncident | Task_FiberReconnect, Task_IPReroute, Task_RANReplan | Task_ValidateRestoration |
| DOR_ProcessReport | ProcessReport | Task_ReportResolution | Task_ReportResolution |
| DOR_ContextEnrichment | ContextEnrichment | Task_QueryKG | — |
| DOR_DiagnoseIncident | DiagnoseIncident | Task_Disambiguate | Task_Disambiguate |
| DOR_Incident | Incident | Task_RecognizeNormalize | — |
| DOR_ApprovalRequest | ApprovalRequest | — | Task_HumanApproval |

## Annotations (post-effects)

_(none)_

## Validation warnings

Self-checks performed by the generator. Severity:
`error` blocks runtime use of this process; 
`warn` is fixable now; `info` is a smell or hint.

| severity | message |
| --- | --- |
| info | DSR_ApprovalDecision (ApprovalDecision) has no consumer task — produced by Task_HumanApproval but unused |
| warn | DSR_StateAssessment: temporal mismatch — consumed by Task_CompareOutcomes (flow pos 12) but produced by Task_ValidateRestoration (flow pos 27, later in document order) |
| warn | Task_RecognizeNormalize receives a cross-lane (A2A) edge but is typed as <task>; should be <serviceTask> |
| warn | Task_CloseTicket receives a cross-lane (A2A) edge but is typed as <task>; should be <serviceTask> |

---

_34 edges · 29 nodes · 5 lanes · 5 DSRs · 8 DORs._
