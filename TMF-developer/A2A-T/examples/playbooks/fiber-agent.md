# Agent: fiber-agent — general playbook

> Process-agnostic agent configuration for the optical transport domain agent: identity binding, MCP tool scope, declared template bindings. Inbound validation (token, binding, schema, write-scope) is performed by the Agent Fabric Trusted Layer under the zero-trust model — not by this agent and not documented here. Per-process participation (which nodes this agent owns in a specific Process Path Graph) lives under `<process>/agents/fiber-agent.md` and is referenced from §processes-participated.

## Agent binding

This playbook binds to agent id `fiber-agent`. Its AgentCard (identity, version, functionalScenario, etomProcesses, domain, deployment, skills, capabilities.extensions, structuredPrompts[]) is served via A2A well-known; this playbook must not redeclare any of those fields.

## MCP tools

Exclusive allowlist — any tool not listed here is denied by default.

| tool | purpose |
|---|---|
| knowledge-graph/topology-lookup | read fiber-span topology, ring membership, backup paths |
| knowledge-graph/inventory-lookup | read equipment inventory for affected span |
| digital-twin/live-impact | read live state for feasibility assessment |
| digital-twin/what-if | simulate proposed reconnect for risk evaluation |
| optical-nms/span-status | read OTDR status, signal loss, fiber health |
| optical-nms/reconnect | execute passive reconnect; scoped to fiber_reconnect_execute only (write) |

## Processes participated

| processId | version | participation file |
|---|---|---|
| Bts0447FaultResolution | 1.0.0 | `fault-resolution-process/agents/fiber-agent.md` |

