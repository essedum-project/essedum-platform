# ip-transport-agent — slice of Bts0447FaultResolution@1.0.0

> Per-agent view from `ip-transport-agent`'s perspective. This agent
> sits at the centre; other lanes are external participants visible
> only at the points where they interact with me. Internal flows of
> other agents are out of scope (security boundary).

## Identity

| field | value |
| --- | --- |
| agent | ip-transport-agent |
| laneId | Lane_IP |
| process | Bts0447FaultResolution@1.0.0 |
| nodes I own | 3 |

## What I own in this process

| nodeId | type | name | templateId |
| --- | --- | --- | --- |
| Task_IPEval | serviceTask  ⚙ A2A receiver (inbound A2A) | ip_feasibility_eval | ip_feasibility_eval |
| Task_IPReroute | serviceTask  ⚙ A2A receiver (inbound A2A) | ip_reroute_execute | ip_reroute_execute |
| BE_IPError | boundary event | — | — |

## Inbound A2A — capabilities I expose

Calls I receive after Token Authority has already validated the
caller's evidenceChain and issued a token. I do **not** re-check
the chain — I trust the token. I just receive a `StructuredPrompt`
(with variables already resolved) and produce my response.

| policyId | templateId | version | autonomy | caller | guard | default | I produce |
| --- | --- | --- | --- | --- | --- | --- | --- |
| POL-E_GW_ForkFeasibility_IPEval | `ip_feasibility_eval` | #latest | managed | main-orchestrator-agent | — |  | **FeasibilityEvaluation** (DSR) |
| POL-E_GW_SelectRepair_IPReroute | `ip_reroute_execute` | #latest | managed | main-orchestrator-agent | `$.executionOrder.selectedAgent == 'ip-transport-agent'` |  | ResolveIncident (DOR) |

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
| DSR_FeasibilityIP | FeasibilityEvaluation | Task_IPEval |

## My internal stages

Sequence flows entirely within my lane. Visible only to me.

_no internal stages — my role here is purely A2A_

## Boundary errors I emit

Interrupting failure events attached to my tasks.

| event | definition | attached to | → target |
| --- | --- | --- | --- |
| BE_IPError | error | Task_IPReroute | CallActivity_Escalate |
