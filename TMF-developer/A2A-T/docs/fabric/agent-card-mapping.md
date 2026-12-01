# Agent-API to AgentCard + Fabric-T Field Mapping

This document maps every field from the agent-api `Agent` schema to its target location in the A2A + A2A-T + Fabric-T stack.

## Mapping Legend

| Target | Description |
|--------|-------------|
| **Core AgentCard** | Standard A2A Agent Card fields |
| **A2A-T Profile** | `TelecomAgentProfile` in Agent Card metadata |
| **Fabric-T Profile** | `FabricAgentProfile` in Fabric-T extension params |
| **Dropped** | Not mapped (redundant or deprecated) |

## Field-by-Field Mapping

### Core Identity

| agent-api Field | Type | Target | Target Field | Notes |
|-----------------|------|--------|-------------|-------|
| `name` | string | Core AgentCard | `name` | Direct map |
| `description` | string | Core AgentCard | `description` | Direct map |
| `version` | string | Core AgentCard | `version` | Direct map |
| `provider` | object | Core AgentCard | `provider` | `{organization, url}` |
| `url` | string | Core AgentCard | `supportedInterfaces[].url` | Endpoint URL |
| *(minted by Fabric)* | string | Registration response | `kid` | Canonical routing key `<org-slug>--<name-slug>-<8hex>`; use in `/agents/{kid}` and `/a2a/{kid}/message:send` |
| *(provider signs)* | array | Core AgentCard | `signatures` | JWS AgentCardSignature entries (RS256, x5c chain); required at `POST /agents` |

### Agent Classification

| agent-api Field | Type | Target | Target Field | Transformation |
|-----------------|------|--------|-------------|----------------|
| `kind` | enum | Fabric-T Profile | `agentKind` | `Kind.UTILITY_BASED` → `AGENT_KIND_UTILITY_BASED` |
| `state` | enum | Fabric-T Profile | `operationalState` | `State.ACTIVE` → `AGENT_OPERATIONAL_STATE_ACTIVE` |
| `functional_scenario` | enum | Fabric-T Profile | `functionalScenario` | `functional_scenario.FAULT_MANAGEMENT` → `FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT` |
| `meta_agent` | bool | Fabric-T Profile | `metaAgent` | Direct map |

### Deployment

| agent-api Field | Type | Target | Target Field | Transformation |
|-----------------|------|--------|-------------|----------------|
| `deployment.layer` | string | Fabric-T Profile | `deployment.layer` | `"RESOURCE"` → `NETWORK_LAYER_NETWORK` (mapping needed) |
| `deployment.domain` | string | Fabric-T Profile | `deployment.domain` | `"WIRELESS"` → `NETWORK_DOMAIN_RAN` |
| `deployment.region` | string | Fabric-T Profile | `deployment.region` | Direct map |
| `deployment.scope` | string | Fabric-T Profile | `deployment.scope` | Direct map |
| `deployment.url` | string | Fabric-T Profile | `deployment.url` | Direct map |

### AI Model

| agent-api Field | Type | Target | Target Field | Notes |
|-----------------|------|--------|-------------|-------|
| `ai_model.LLM_Locator[]` | array | Fabric-T Profile | `aiModel.llms[]` | Each entry maps to `LLMLocator` |
| `ai_model.LLM_Locator[].model_name` | string | Fabric-T | `llms[].modelName` | Direct map |
| `ai_model.LLM_Locator[].access_mode` | enum | Fabric-T | `llms[].accessMode` | `AccessMode.INTERNAL_SERVICE` → `LLM_ACCESS_MODE_INTERNAL_SERVICE` |
| `ai_model.LLM_Locator[].url` | string | Fabric-T | `llms[].url` | Direct map |
| `ai_model.ML_Agent[]` | array | Fabric-T Profile | `aiModel.mlModels[]` | Each entry maps to `MLModel` |

### Capabilities & Skills

| agent-api Field | Type | Target | Target Field | Notes |
|-----------------|------|--------|-------------|-------|
| `capabilities[]` | array | Core AgentCard + Fabric-T | `skills[]` + `capabilities[]` | Split: name/description → `AgentSkill`, inputs/outputs → `FabricCapability` |
| `capabilities[].name` | string | Core AgentCard | `skills[].name` | Direct map |
| `capabilities[].description` | string | Core AgentCard | `skills[].description` | Direct map |
| `capabilities[].inputs` | array | Fabric-T Profile | `capabilities[].inputs` | Extended capability data |
| `capabilities[].outputs` | array | Fabric-T Profile | `capabilities[].outputs` | Extended capability data |

### Goals & Objectives

| agent-api Field | Type | Target | Target Field | Notes |
|-----------------|------|--------|-------------|-------|
| `goals[]` | array | Fabric-T Profile | `goals[]` | Each maps to `Goal` message |
| `goals[].description` | string | Fabric-T | `goals[].description` | Direct map |
| `goals[].target_state` | string | Fabric-T | `goals[].targetState` | Direct map |
| `goals[].state` | enum | Fabric-T | `goals[].state` | `GoalState.ACTIVE` → `GOAL_STATE_ACTIVE` |
| `objectives[]` | array | Fabric-T Profile | `objectives[]` | Each maps to `Objective` message |
| `objectives[].utility_function` | object | Fabric-T | `objectives[].metrics[]` | Split into `UtilityMetric` entries |

### Memory & Rules

| agent-api Field | Type | Target | Target Field | Notes |
|-----------------|------|--------|-------------|-------|
| `memory[]` | array | Fabric-T Profile | `memories[]` | Each maps to `AgentMemory` |
| `memory[].type` | enum | Fabric-T | `memories[].memoryType` | `MemoryType.WORKING` → `MEMORY_TYPE_WORKING` |
| `rules[]` | array | Fabric-T Profile | `rules[]` | Each maps to `Rule` message |

### Broker Configuration

| agent-api Field | Type | Target | Target Field | Notes |
|-----------------|------|--------|-------------|-------|
| `broker_topics[]` | array | FabricConfig (returned on registration) | `fabricConfig.brokerTopics[]` | Not in Agent Card; returned by Fabric |

### Communication Endpoints

| agent-api Endpoint | Target | Mechanism |
|--------------------|--------|-----------|
| `POST /chat` | A2A `SendMessage` | Standard A2A (no extension needed) |
| `POST /delegate` | A2A `SendMessage` + Task-T | Extension metadata |
| `POST /negotiate` | A2A `SendMessage` + Negotiation-T | Extension metadata |
| `POST /escalate` | A2A `SendMessage` + Fabric-T Escalation | Extension metadata |
| `POST /debate` | A2A `SendMessage` + Fabric-T Debate | Extension metadata |
| `POST /report` | A2A push notification + Fabric-T Report | Extension metadata |

## Bidirectional Mapping

### AgentCard → agent-api

To convert an A2A Agent Card back to agent-api format:
1. Core fields (`name`, `description`, `version`) map directly
2. Read `TelecomAgentProfile` from `metadata.telecomAgentProfile`
3. Read `FabricAgentProfile` from Fabric-T extension `params`
4. Merge `skills[]` + `FabricCapability[]` back into `capabilities[]`
5. Reconstruct deployment from Fabric-T `deployment` field
