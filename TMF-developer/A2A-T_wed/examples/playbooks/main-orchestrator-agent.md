# Agent: main-orchestrator-agent — general playbook

> Process-agnostic agent configuration for the orchestrator role: identity binding, MCP tool scope, and the list of processes this orchestrator executes. Execution semantics (graph traversal, gateway evaluation, compile+dispatch, guard language, inbound validation) are defined by the Fabric orchestration protocol and the Fabric-T Trusted Layer, not here. Canonical Process Path Graphs live under `<process>/process.md`; this orchestrator's participation slice (which lanes/nodes it owns within each graph) lives under `<process>/agents/main-orchestrator-agent.md` — both are referenced from §known-processes.

## Agent binding

This playbook binds to agent id `main-orchestrator-agent`. Its AgentCard (identity, version, functionalScenario, etomProcesses, deployment, skills, capabilities.extensions, structuredPrompts[]) is served via A2A well-known; this playbook must not redeclare any of those fields. The agent id matches the lane label used in every Process Path Graph this orchestrator participates in (see §known-processes), so runtime routing through the Trusted Layer (`agentFrom` / `agentTo`) resolves consistently.

## MCP tools

Exclusive allowlist — any tool not listed here is denied by default.

| tool | purpose |
|---|---|
| prompt-registry/get-template | resolve templateId → Structured Prompt template |
| agent-registry/discover | resolve lane → AgentCard + endpoint |
| knowledge-graph/topology-lookup | used by internal context-preparation handlers |
| knowledge-graph/sla-lookup | used by internal context-preparation handlers |
| knowledge-graph/history-lookup | used during disambiguation |
| digital-twin/live-impact | used by internal risk-assessment handlers |
| digital-twin/what-if | used by internal simulation handlers |

## Known processes

| processId | version | canonical graph | orchestrator participation slice |
|---|---|---|---|
| Bts0447FaultResolution | 1.0.0 | `fault-resolution-process/process.md` | `fault-resolution-process/agents/main-orchestrator-agent.md` |
