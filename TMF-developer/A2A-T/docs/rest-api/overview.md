# A2A-T REST API Overview

## Base URL

```
https://agent-fabric-api.boyle-rc.org
```

All endpoints are served from the root. There is no `/fabric/v1/` path prefix.

## Endpoints Summary

### Agent Registry

| Method | Path | Description |
|--------|------|-------------|
| POST | `/agents` | Register an agent |
| POST | `/agents:search` | Search/discover agents |
| GET | `/agents` | List all agents |
| GET | `/agents/{kid}` | Get agent by `kid` or `agent_id` |
| PUT | `/agents/{kid}` | Update agent profile |
| DELETE | `/agents/{kid}` | Deregister agent |
| GET | `/agents/{kid}/status` | Get operational state |
| GET | `/agents/{kid}/goals` | List agent goals |
| PUT | `/agents/{kid}/goals` | Upsert agent goals |
| DELETE | `/agents/{kid}/goals/{goal_id}` | Delete a goal |
| GET | `/agents/{kid}/objectives` | List agent objectives |
| PUT | `/agents/{kid}/objectives` | Upsert agent objectives |
| DELETE | `/agents/{kid}/objectives/{objective_id}` | Delete an objective |

### A2A Message Routing

| Method | Path | Description |
|--------|------|-------------|
| POST | `/a2a/{kid}/message:send` | Route A2A message to agent by `kid` |
| POST | `/a2a/{kid}/message:stream` | Route streaming message (SSE) |
| GET | `/a2a/{kid}/tasks` | List tasks for agent |
| GET | `/a2a/{kid}/tasks/{task_id}` | Get a task |
| POST | `/a2a/{kid}/tasks/{task_id}:cancel` | Cancel a task |
| POST | `/a2a/{kid}/tasks/{task_id}:subscribe` | Subscribe to task updates |

### Catalog

| Method | Path | Description |
|--------|------|-------------|
| GET/POST | `/resources` | List / add resources |
| GET/PUT/DELETE | `/resources/{id}` | Manage resource |
| GET/POST | `/tools` | List / add tools |
| GET/PUT/DELETE | `/tools/{id}` | Manage tool |
| GET/POST | `/llms` | List / add LLM locators |

### PKI / Agent Certs

| Method | Path | Description |
|--------|------|-------------|
| GET | `/pki/jwks.json` | Public JWKS for Fabric CA |
| GET | `/pki/ca.pem` | Fabric CA certificate |
| POST | `/agents/{kid}/certs` | Issue leaf cert to agent |

## Authentication

Two authentication schemes are enforced:

| Layer | Mechanism | Description |
|-------|-----------|-------------|
| **Transport** | **Mutual TLS** | Client presents a certificate issued by the Catalyst Intermediate CA |
| **Application** | **JWS signature** | `POST /agents` requires `signatures` in the agent card body |

Optional bearer token or API key auth may be enabled via `AGENT_FABRIC_AUTH_REQUIRED`.

## Extension Activation

Send the `A2A-Extensions` header to activate A2A-T profiles:

```http
POST /agents HTTP/1.1
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1

POST /a2a/{kid}/message:send HTTP/1.1
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/task-t/nl/v1
X-Agent-Id: {sender-kid}
```

## `kid` — Canonical Routing Key

The Fabric assigns every registered agent a `kid` of the form:

```
<org-slug>--<name-slug>-<8hex>
```

Example: `test-provider-1--wireless-agent-a1b2c3d4`

Use `kid` wherever the API accepts `{kid}` or `{agent_id}`.

## Error Format

```json
{
  "detail": "x5c_chain_invalid"
}
```

Common error strings:

| Value | Meaning |
|-------|---------|
| `x5c_chain_invalid` | Provider cert chain not trusted |
| `signature_invalid` | JWS signature verification failed |
| `agent_already_registered` | Duplicate name + provider |
| `no backing endpoint` | AgentGateway routing not yet propagated (transient) |

## Interactive Docs

- Swagger UI: `GET /docs`
- Redoc: `GET /redoc`
- OpenAPI spec: `GET /openapi.json`
