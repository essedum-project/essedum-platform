# ran-agent — slice of Bts0447FaultResolution@1.0.0

> Per-agent view from `ran-agent`'s perspective. This agent
> sits at the centre; other lanes are external participants visible
> only at the points where they interact with me. Internal flows of
> other agents are out of scope (security boundary).

## Identity

| field | value |
| --- | --- |
| agent | ran-agent |
| laneId | Lane_RAN |
| process | Bts0447FaultResolution@1.0.0 |
| nodes I own | 3 |

## What I own in this process

| nodeId | type | name | templateId |
| --- | --- | --- | --- |
| Task_RANEval | serviceTask  ⚙ A2A receiver (inbound A2A) | ran_feasibility_eval | ran_feasibility_eval |
| Task_RANReplan | serviceTask  ⚙ A2A receiver (inbound A2A) | ran_replan_execute | ran_replan_execute |
| BE_RANError | boundary event | — | — |

## Inbound A2A — capabilities I expose

Calls I receive after Token Authority has already validated the
caller's evidenceChain and issued a token. I do **not** re-check
the chain — I trust the token. I just receive a `StructuredPrompt`
(with variables already resolved) and produce my response.

| policyId | templateId | version | autonomy | caller | guard | default | I produce |
| --- | --- | --- | --- | --- | --- | --- | --- |
| POL-E_GW_ForkFeasibility_RANEval | `ran_feasibility_eval` | #latest | managed | main-orchestrator-agent | — |  | **FeasibilityEvaluation** (DSR) |
| POL-E_GW_SelectRepair_RANReplan | `ran_replan_execute` | #latest | managed | main-orchestrator-agent | `$.executionOrder.selectedAgent == 'ran-agent'` |  | ResolveIncident (DOR) |

## Outbound A2A — calls I dispatch

For each call, I must build the cumulative DSR `evidenceChain`
from tokens issued upstream and pass it to `compile_structured_prompt`.
Token Authority validates the chain before issuing my dispatch token.

_no outbound A2A — I do not initiate dispatches in this process._

## DSRs I produce

Token-bound evidence emitted by my tasks. After each successful
response the tokenId lands in the audit ledger; downstream
callers reference it in their evidenceChain.

| refId | type | produced by my task |
| --- | --- | --- |
| DSR_FeasibilityRAN | FeasibilityEvaluation | Task_RANEval |

## My internal stages

Sequence flows entirely within my lane. Visible only to me.

_no internal stages — my role here is purely A2A_

## Boundary errors I emit

Interrupting failure events attached to my tasks.

| event | definition | attached to | → target |
| --- | --- | --- | --- |
| BE_RANError | error | Task_RANReplan | CallActivity_Escalate |
