# main-orchestrator-agent — slice of Bts0447FaultResolution@1.0.0

> Per-agent view from `main-orchestrator-agent`'s perspective. This agent
> sits at the centre; other lanes are external participants visible
> only at the points where they interact with me. Internal flows of
> other agents are out of scope (security boundary).

## Identity

| field | value |
| --- | --- |
| agent | main-orchestrator-agent |
| laneId | Lane_Orchestrator |
| process | Bts0447FaultResolution@1.0.0 |
| nodes I own | 15 |

## What I own in this process

| nodeId | type | name | templateId |
| --- | --- | --- | --- |
| Task_QueryKG | task (internal) | Query KG Context | — |
| Task_RecognizeNormalize | task (internal) | Recognize and Normalize | — |
| Task_Disambiguate | task (internal) | Disambiguate Backhaul or Radio | — |
| Task_CompareOutcomes | task (internal) | Compare Outcomes | — |
| Task_ValidateRestoration | task (internal) | Validate on Digital Twin | — |
| Task_ReportResolution | task (internal) | Report Resolution | — |
| Task_HumanApproval | manualTask  ✋ human | NOC Approval Required | — |
| Event_RepairTimeout | intermediate-catch event | SLA Timeout PT10M | — |
| Event_RepairCompleted | intermediate-catch event | Repair Completed | — |
| GW_DomainClear | exclusiveGateway | Domain clear? | — |
| GW_HighRisk | exclusiveGateway | High risk? | — |
| GW_SelectRepair | exclusiveGateway | Selected repair path? | — |
| GW_ForkFeasibility | parallelGateway | Fork - Evaluate All Options | — |
| GW_JoinFeasibility | parallelGateway | All evaluated | — |
| GW_WaitRepairResult | eventBasedGateway | Wait - Repair Result | — |

## Inbound A2A — capabilities I expose

Calls I receive after Token Authority has already validated the
caller's evidenceChain and issued a token. I do **not** re-check
the chain — I trust the token. I just receive a `StructuredPrompt`
(with variables already resolved) and produce my response.

_no inbound A2A — I am not an A2A receiver in this process._

## Outbound A2A — calls I dispatch

For each call, I must build the cumulative DSR `evidenceChain`
from tokens issued upstream and pass it to `compile_structured_prompt`.
Token Authority validates the chain before issuing my dispatch token.

### POL-E_GW_ForkFeasibility_FiberEval

| field | value |
| --- | --- |
| callee | fiber-agent |
| template | `fiber_feasibility_eval` @ #latest (managed) |
| dispatch at | GW_ForkFeasibility → Task_FiberEval |
| guard | — |
| default arm | no |
| evidenceChain I must present | — |
| callee will produce | **FeasibilityEvaluation** (DSR) |

### POL-E_GW_ForkFeasibility_IPEval

| field | value |
| --- | --- |
| callee | ip-transport-agent |
| template | `ip_feasibility_eval` @ #latest (managed) |
| dispatch at | GW_ForkFeasibility → Task_IPEval |
| guard | — |
| default arm | no |
| evidenceChain I must present | — |
| callee will produce | **FeasibilityEvaluation** (DSR) |

### POL-E_GW_ForkFeasibility_RANEval

| field | value |
| --- | --- |
| callee | ran-agent |
| template | `ran_feasibility_eval` @ #latest (managed) |
| dispatch at | GW_ForkFeasibility → Task_RANEval |
| guard | — |
| default arm | no |
| evidenceChain I must present | — |
| callee will produce | **FeasibilityEvaluation** (DSR) |

### POL-E_GW_SelectRepair_FiberReconnect

| field | value |
| --- | --- |
| callee | fiber-agent |
| template | `fiber_reconnect_execute` @ #latest (managed) |
| dispatch at | GW_SelectRepair → Task_FiberReconnect |
| guard | — |
| default arm | yes |
| evidenceChain I must present | **ApprovalDecision** ←Task_HumanApproval, **FeasibilityEvaluation** ←Task_FiberEval, **FeasibilityEvaluation** ←Task_IPEval, **FeasibilityEvaluation** ←Task_RANEval |
| callee will produce | ResolveIncident (DOR) |

### POL-E_GW_SelectRepair_IPReroute

| field | value |
| --- | --- |
| callee | ip-transport-agent |
| template | `ip_reroute_execute` @ #latest (managed) |
| dispatch at | GW_SelectRepair → Task_IPReroute |
| guard | `$.executionOrder.selectedAgent == 'ip-transport-agent'` |
| default arm | no |
| evidenceChain I must present | **ApprovalDecision** ←Task_HumanApproval, **FeasibilityEvaluation** ←Task_FiberEval, **FeasibilityEvaluation** ←Task_IPEval, **FeasibilityEvaluation** ←Task_RANEval |
| callee will produce | ResolveIncident (DOR) |

### POL-E_GW_SelectRepair_RANReplan

| field | value |
| --- | --- |
| callee | ran-agent |
| template | `ran_replan_execute` @ #latest (managed) |
| dispatch at | GW_SelectRepair → Task_RANReplan |
| guard | `$.executionOrder.selectedAgent == 'ran-agent'` |
| default arm | no |
| evidenceChain I must present | **ApprovalDecision** ←Task_HumanApproval, **FeasibilityEvaluation** ←Task_FiberEval, **FeasibilityEvaluation** ←Task_IPEval, **FeasibilityEvaluation** ←Task_RANEval |
| callee will produce | ResolveIncident (DOR) |

## DSRs I produce

Token-bound evidence emitted by my tasks. After each successful
response the tokenId lands in the audit ledger; downstream
callers reference it in their evidenceChain.

| refId | type | produced by my task |
| --- | --- | --- |
| DSR_StateAssessment | StateAssessment | Task_ValidateRestoration |
| DSR_ApprovalDecision | ApprovalDecision | Task_HumanApproval |

## My internal stages

Sequence flows entirely within my lane. Visible only to me.

| edgeId | from | to | label | guard | default |
| --- | --- | --- | --- | --- | --- |
| E_RecognizeNormalize_QueryKG | Task_RecognizeNormalize | Task_QueryKG | — | — |  |
| E_QueryKG_GW_DomainClear | Task_QueryKG | GW_DomainClear | — | — |  |
| E_GW_DomainClear_Disambiguate | GW_DomainClear | Task_Disambiguate | — | — | yes |
| E_Disambiguate_GW_DomainClear | Task_Disambiguate | GW_DomainClear | — | — |  |
| E_GW_DomainClear_GW_ForkFeasibility | GW_DomainClear | GW_ForkFeasibility | — | `#Previous != null` |  |
| E_GW_JoinFeasibility_CompareOutcomes | GW_JoinFeasibility | Task_CompareOutcomes | — | — |  |
| E_CompareOutcomes_GW_HighRisk | Task_CompareOutcomes | GW_HighRisk | — | — |  |
| E_GW_HighRisk_HumanApproval | GW_HighRisk | Task_HumanApproval | — | `$.executionOrder.riskLevel == 'medium' || $.executionOrder.riskLevel == 'high'` |  |
| E_GW_HighRisk_GW_SelectRepair | GW_HighRisk | GW_SelectRepair | — | — | yes |
| E_HumanApproval_GW_SelectRepair | Task_HumanApproval | GW_SelectRepair | — | — |  |
| E_GW_WaitRepairResult_Event_RepairCompleted | GW_WaitRepairResult | Event_RepairCompleted | — | — |  |
| E_GW_WaitRepairResult_Event_RepairTimeout | GW_WaitRepairResult | Event_RepairTimeout | — | — |  |
| E_Event_RepairCompleted_ValidateRestoration | Event_RepairCompleted | Task_ValidateRestoration | — | — |  |
| E_ValidateRestoration_ReportResolution | Task_ValidateRestoration | Task_ReportResolution | — | — |  |
