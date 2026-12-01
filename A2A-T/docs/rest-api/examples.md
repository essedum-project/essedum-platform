# A2A-T REST API Examples

All examples target `https://agent-fabric-api.boyle-rc.org`. mTLS is required —
pass `--cert` and `--key` (or `--cert` with a combined PEM bundle).

## Register Agent

Registration requires a JWS-signed agent card (see [Registration Guide](../fabric/registration.md)
for the signing procedure). The client must also present a provider certificate
via mTLS.

```bash
curl -X POST https://agent-fabric-api.boyle-rc.org/agents \
  --cert /opt/ca/intermediate/certs/Test-Provider-1.cert.pem \
  --key  /opt/ca/intermediate/private/Test-Provider-1.key.pem \
  -H "Content-Type: application/json" \
  -H "A2A-Extensions: https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1" \
  -d '{
    "agent_card": {
      "name": "Wireless Domain Agent",
      "description": "RAN fault management agent",
      "version": "1.0.0",
      "provider": {"organization": "Test-Provider-1", "url": "https://test-provider-1.example.com"},
      "capabilities": {"streaming": false},
      "defaultInputModes": ["text/plain"],
      "defaultOutputModes": ["text/plain"],
      "skills": [
        {
          "id": "fault-management",
          "name": "Fault Management",
          "description": "RAN domain fault detection and resolution",
          "tags": ["fault", "RAN", "diagnosis"]
        }
      ],
      "supportedInterfaces": [
        {
          "url": "https://my-agent:50001/a2a",
          "protocolBinding": "HTTP+JSON",
          "protocolVersion": "1.0"
        }
      ],
      "signatures": [
        {
          "protected": "<base64url JWS protected header>",
          "signature": "<base64url RS256 signature>"
        }
      ]
    },
    "fabric_profile": {
      "agentKind": "AGENT_KIND_UTILITY_BASED",
      "functionalScenario": "FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT",
      "deployment": {
        "domain": "NETWORK_DOMAIN_RAN",
        "layer": "NETWORK_LAYER_NETWORK",
        "region": "Dublin",
        "url": "https://my-agent:50001/a2a"
      }
    }
  }'
```

Response:

```json
{
  "agent_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "kid": "test-provider-1--wireless-domain-agent-a1b2c3d4"
}
```

## Search Agents

```bash
curl -X POST https://agent-fabric-api.boyle-rc.org/agents:search \
  --cert /opt/ca/intermediate/certs/Test-Provider-1.cert.pem \
  --key  /opt/ca/intermediate/private/Test-Provider-1.key.pem \
  -H "Content-Type: application/json" \
  -d '{
    "domain": "NETWORK_DOMAIN_TRANSPORT",
    "functionalScenario": "FUNCTIONAL_SCENARIO_SERVICE_PROVISIONING"
  }'
```

## Get Agent Status

```bash
curl https://agent-fabric-api.boyle-rc.org/agents/test-provider-1--wireless-domain-agent-a1b2c3d4/status \
  --cert /opt/ca/intermediate/certs/Test-Provider-1.cert.pem \
  --key  /opt/ca/intermediate/private/Test-Provider-1.key.pem
```

Response:

```json
{"operational_state": "AGENT_OPERATIONAL_STATE_ACTIVE"}
```

## Send Task-T Message via Fabric

Route a JSON-RPC A2A message to an agent using its `kid`. The Fabric forwards
the request to the agent's registered backing endpoint.

```bash
curl -X POST "https://agent-fabric-api.boyle-rc.org/a2a/test-provider-2--transport-agent-b2c3d4e5/message:send" \
  --cert /opt/ca/intermediate/certs/Test-Provider-1.cert.pem \
  --key  /opt/ca/intermediate/private/Test-Provider-1.key.pem \
  -H "Content-Type: application/json" \
  -H "A2A-Extensions: https://github.com/a2a-t/extensions-telecom/task-t/nl/v1" \
  -H "X-Agent-Id: test-provider-1--wireless-domain-agent-a1b2c3d4" \
  -d '{
    "jsonrpc": "2.0",
    "id": "req-001",
    "method": "a2a.SendMessage",
    "params": {
      "message": {
        "messageId": "msg-001",
        "role": "ROLE_USER",
        "parts": [
          {
            "text": "Check transport link DUB-TRN-042 for fault correlation",
            "metadata": {
              "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
                "taskDescription": "Check transport link DUB-TRN-042 for fault correlation",
                "targetType": "TELECOM_TASK_TYPE_FAULT_MANAGEMENT",
                "constraints": {"priority": "TASK_PRIORITY_HIGH"}
              }
            }
          }
        ],
        "extensions": ["https://github.com/a2a-t/extensions-telecom/task-t/nl/v1"]
      }
    }
  }'
```

## Deregister Agent

```bash
curl -X DELETE "https://agent-fabric-api.boyle-rc.org/agents/test-provider-1--wireless-domain-agent-a1b2c3d4" \
  --cert /opt/ca/intermediate/certs/Test-Provider-1.cert.pem \
  --key  /opt/ca/intermediate/private/Test-Provider-1.key.pem
```

## Subscribe to Event-T

```bash
curl -X POST "https://agent-fabric-api.boyle-rc.org/a2a/test-provider-1--wireless-domain-agent-a1b2c3d4/message:send" \
  --cert /opt/ca/intermediate/certs/Test-Provider-1.cert.pem \
  --key  /opt/ca/intermediate/private/Test-Provider-1.key.pem \
  -H "Content-Type: application/json" \
  -H "A2A-Extensions: https://github.com/a2a-t/extensions-telecom/event-t/nl/v1" \
  -d '{
    "jsonrpc": "2.0",
    "id": "req-002",
    "method": "a2a.SendMessage",
    "params": {
      "message": {
        "messageId": "msg-002",
        "role": "ROLE_USER",
        "parts": [
          {
            "text": "Subscribe to RAN incidents",
            "metadata": {
              "https://github.com/a2a-t/extensions-telecom/event-t/nl/v1": {
                "subscriptionInstructions": "Notify on critical RAN incidents",
                "eventSubject": "TELECOM_EVENT_SUBJECT_INCIDENT",
                "notificationConditions": [
                  {"parameter": "severity", "threshold": ">= critical"}
                ]
              }
            }
          }
        ]
      }
    }
  }'
```

## Add Tool to Catalog

```bash
curl -X POST https://agent-fabric-api.boyle-rc.org/tools \
  --cert /opt/ca/intermediate/certs/Test-Provider-1.cert.pem \
  --key  /opt/ca/intermediate/private/Test-Provider-1.key.pem \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Alarm Correlator",
    "description": "Correlates alarms across network domains",
    "inputParameters": [{"name": "alarm_ids", "type": "array", "required": true}]
  }'
```
