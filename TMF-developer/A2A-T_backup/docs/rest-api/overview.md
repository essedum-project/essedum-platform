# A2A-T REST API Overview

## Base URLs

The A2A-T REST API combines core A2A endpoints with Fabric-T REST endpoints served from the same base URL.

## Endpoints Summary

### Core A2A (11 endpoints)
Standard A2A HTTP+JSON/REST binding with A2A-T extension metadata in request/response payloads.

| Method | Path | Description |
|--------|------|-------------|
| POST | `/message:send` | Send message (with Task-T/Event-T/Negotiation-T metadata) |
| POST | `/message:stream` | Send streaming message (SSE) |
| GET | `/tasks/{id}` | Get task |
| GET | `/tasks` | List tasks |
| POST | `/tasks/{id}:cancel` | Cancel task |
| POST | `/tasks/{id}:subscribe` | Subscribe to task |
| POST | `/tasks/{id}/pushNotificationConfigs` | Create push config |
| GET | `/tasks/{id}/pushNotificationConfigs/{configId}` | Get push config |
| GET | `/tasks/{id}/pushNotificationConfigs` | List push configs |
| DELETE | `/tasks/{id}/pushNotificationConfigs/{configId}` | Delete push config |
| GET | `/extendedAgentCard` | Get Agent Card |

### Fabric-T REST (28 endpoints)
Dedicated REST endpoints for Fabric operations.

| Category | Endpoints |
|----------|-----------|
| Agent Registry | 7 (register, list, search, get, update, delete, status) |
| Agent Goals | 3 (list, upsert, delete) |
| Agent Objectives | 3 (list, upsert, delete) |
| Resource Catalog | 5 (CRUD) |
| Tool Catalog | 5 (CRUD) |
| LLM Registry | 5 (CRUD) |

## Authentication

Three schemes supported:
- **Bearer token**: `Authorization: Bearer <token>`
- **OAuth2**: Client credentials flow with `fabric:read`/`fabric:write` scopes
- **API Key**: `X-API-Key: <key>`

## Extension Activation

```http
POST /message:send HTTP/1.1
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/task-t/nl/v1
```

## Error Format

```json
{
  "error": {
    "code": 404,
    "status": "NOT_FOUND",
    "message": "Resource not found",
    "details": [{
      "@type": "type.googleapis.com/google.rpc.ErrorInfo",
      "reason": "AGENT_NOT_FOUND",
      "domain": "a2a-t.telecom"
    }]
  }
}
```

## OpenAPI Spec

Interactive docs: `GET /docs` (Swagger UI) or `GET /redoc` (Redoc)

Spec file: `specification/openapi/a2a_telecom_rest.yaml`
