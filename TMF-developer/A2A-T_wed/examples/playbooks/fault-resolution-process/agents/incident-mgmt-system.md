# incident-mgmt-system — slice of Bts0447FaultResolution@1.0.0

> Per-agent view from `incident-mgmt-system`'s perspective. This agent
> sits at the centre; other lanes are external participants visible
> only at the points where they interact with me. Internal flows of
> other agents are out of scope (security boundary).

## Identity

| field | value |
| --- | --- |
| agent | incident-mgmt-system |
| laneId | Lane_FMS |
| process | Bts0447FaultResolution@1.0.0 |
| nodes I own | 5 |

## What I own in this process

| nodeId | type | name | templateId |
| --- | --- | --- | --- |
| Task_CloseTicket | task (internal) | Close Ticket | — |
| CallActivity_Escalate | callActivity (cross-process) | Escalate (Call Escalation Process) | — |
| StartEvent_Fault | start event | Incident Received | — |
| EndEvent_Escalated | end event | Escalated | — |
| EndEvent_Closed | end event | Ticket Closed | — |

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

_no outbound A2A — I do not initiate dispatches in this process._

## DSRs I produce

Token-bound evidence emitted by my tasks. After each successful
response the tokenId lands in the audit ledger; downstream
callers reference it in their evidenceChain.

_I produce no DSRs in this process._

## My internal stages

Sequence flows entirely within my lane. Visible only to me.

| edgeId | from | to | label | guard | default |
| --- | --- | --- | --- | --- | --- |
| E_CloseTicket_EndEvent_Closed | Task_CloseTicket | EndEvent_Closed | — | — |  |
| E_CallActivity_Escalate_EndEvent_Escalated | CallActivity_Escalate | EndEvent_Escalated | — | — |  |
