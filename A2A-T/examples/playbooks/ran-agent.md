# Agent: ran-agent — general playbook

> Process-agnostic agent configuration for the radio access network domain agent: identity binding, MCP tool scope, declared template bindings. Inbound validation (token, binding, schema, write-scope) is performed by the Agent Fabric Trusted Layer under the zero-trust model — not by this agent and not documented here. Per-process participation (which nodes this agent owns in a specific Process Path Graph) lives under `<process>/agents/ran-agent.md` and is referenced from §processes-participated.

## Agent binding

This playbook binds to agent id `ran-agent`. Its AgentCard (identity, version, functionalScenario, etomProcesses, domain, deployment, skills, capabilities.extensions, structuredPrompts[]) is served via A2A well-known; this playbook must not redeclare any of those fields.

## MCP tools

Exclusive allowlist — any tool not listed here is denied by default.

| tool | purpose |
|---|---|
| knowledge-graph/topology-lookup | read RAN cell topology, neighbour relations, coverage overlaps |
| knowledge-graph/inventory-lookup | read radio equipment inventory for affected site |
| knowledge-graph/sla-lookup | read coverage/capacity SLA targets for affected cells |
| digital-twin/live-impact | read live state for RAN feasibility assessment |
| digital-twin/what-if | simulate proposed replan (parameter changes, neighbour additions) for risk evaluation |
| ran-oss/cell-status | read live cell KPIs (RSRP, throughput, active users) |
| ran-oss/replan | execute RAN parameter replan; scoped to ran_replan_execute only (write) |

## Processes participated

| processId | version | participation file |
|---|---|---|
| Bts0447FaultResolution | 1.0.0 | `fault-resolution-process/agents/ran-agent.md` |
