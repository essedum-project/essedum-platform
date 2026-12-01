# Agent: incident-mgmt-system — general playbook

> Process-agnostic agent configuration for the Fault Management System (FMS) acting as an A2A-T agent: identity binding, MCP tool scope, declared template bindings. Inbound validation (token, binding, schema, write-scope) is performed by the Agent Fabric Trusted Layer under the zero-trust model — not by this agent and not documented here. Per-process participation (which nodes this agent owns in a specific Process Path Graph) lives under `<process>/agents/incident-mgmt-system.md` and is referenced from §processes-participated.

## Agent binding

This playbook binds to agent id `incident-mgmt-system`. Its AgentCard (identity, version, functionalScenario, etomProcesses, domain, deployment, skills, capabilities.extensions, structuredPrompts[]) is served via A2A well-known; this playbook must not redeclare any of those fields.

## MCP tools

Exclusive allowlist — any tool not listed here is denied by default.

| tool | purpose |
|---|---|
| fms/ticket-create | open a new incident ticket (entry point of incident-handling processes) |
| fms/ticket-update | update ticket state, priority, assignee, attached evidence |
| fms/ticket-close | close ticket with final resolution code; scoped to close_ticket only (write) |
| fms/ticket-escalate | hand off ticket to the escalation process (call-activity boundary) |
| knowledge-graph/incident-classify | classify raw incident payload into a typed incidentObject |
| knowledge-graph/sla-lookup | read SLA deadlines applicable to the incident category |

## Processes participated

| processId | version | participation file |
|---|---|---|
| Bts0447FaultResolution | 1.0.0 | `fault-resolution-process/agents/incident-mgmt-system.md` |
