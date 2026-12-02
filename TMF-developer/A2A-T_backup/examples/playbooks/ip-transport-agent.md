# Agent: ip-transport-agent — general playbook

> Process-agnostic agent configuration for the IP transport domain agent: identity binding, MCP tool scope, declared template bindings. Inbound validation (token, binding, schema, write-scope) is performed by the Agent Fabric Trusted Layer under the zero-trust model — not by this agent and not documented here. Per-process participation (which nodes this agent owns in a specific Process Path Graph) lives under `<process>/agents/ip-transport-agent.md` and is referenced from §processes-participated.

## Agent binding

This playbook binds to agent id `ip-transport-agent`. Its AgentCard (identity, version, functionalScenario, etomProcesses, domain, deployment, skills, capabilities.extensions, structuredPrompts[]) is served via A2A well-known; this playbook must not redeclare any of those fields.

## MCP tools

Exclusive allowlist — any tool not listed here is denied by default.

| tool | purpose |
|---|---|
| knowledge-graph/topology-lookup | read IP path topology, BGP peerings, alternate routes |
| knowledge-graph/inventory-lookup | read IP equipment inventory for affected segment |
| digital-twin/live-impact | read live state for IP feasibility assessment |
| digital-twin/what-if | simulate proposed reroute for risk evaluation |
| ip-nms/path-status | read live BGP/IGP path status, link utilisation |
| ip-nms/reroute | execute IP reroute; scoped to ip_reroute_execute only (write) |

## Processes participated

| processId | version | participation file |
|---|---|---|
| Bts0447FaultResolution | 1.0.0 | `fault-resolution-process/agents/ip-transport-agent.md` |
