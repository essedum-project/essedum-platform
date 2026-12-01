# A2A-T REST API Examples

## Register Agent

```bash
curl -X POST https://agent-fabric-api.boyle-rc.org/fabric/v1/agents \
  -H "Content-Type: application/json" \
  -H "A2A-Extensions: https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1" \
  -d '{
    "name": "Wireless Domain Agent",
    "version": "1.0.0",
    "agentKind": "AGENT_KIND_UTILITY_BASED",
    "deployment": {"domain": "NETWORK_DOMAIN_RAN", "region": "Dublin"}
  }'
```

## Search Agents

```bash
curl -X POST https://agent-fabric-api.boyle-rc.org/fabric/v1/agents:search \
  -H "Content-Type: application/json" \
  -d '{"deploymentDomain": "NETWORK_DOMAIN_RAN", "capabilityDescription": "fault diagnosis"}'
```

## Send Task-T Message

```bash
curl -X POST https://agent-fabric-api.boyle-rc.org/message:send \
  -H "Content-Type: application/json" \
  -H "A2A-Extensions: https://github.com/a2a-t/extensions-telecom/task-t/nl/v1" \
  -d '{
    "message": {
      "messageId": "msg-001",
      "role": "ROLE_USER",
      "parts": [{
        "text": "Diagnose fault on DUB-RAN-042",
        "metadata": {
          "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
            "taskDescription": "Diagnose fault on cell site DUB-RAN-042",
            "targetType": "TELECOM_TASK_TYPE_FAULT_MANAGEMENT",
            "constraints": {"priority": "TASK_PRIORITY_HIGH"}
          }
        }
      }],
      "extensions": ["https://github.com/a2a-t/extensions-telecom/task-t/nl/v1"]
    }
  }'
```

## Subscribe to Events

```bash
curl -X POST https://agent-fabric-api.boyle-rc.org/message:send \
  -H "Content-Type: application/json" \
  -H "A2A-Extensions: https://github.com/a2a-t/extensions-telecom/event-t/nl/v1" \
  -d '{
    "message": {
      "parts": [{
        "text": "Subscribe to RAN incidents",
        "metadata": {
          "https://github.com/a2a-t/extensions-telecom/event-t/nl/v1": {
            "subscriptionInstructions": "Notify on critical RAN incidents",
            "eventSubject": "TELECOM_EVENT_SUBJECT_INCIDENT",
            "notificationConditions": [{"parameter": "severity", "threshold": ">= critical"}]
          }
        }
      }]
    }
  }'
```

## Add Tool to Catalog

```bash
curl -X POST https://agent-fabric-api.boyle-rc.org/fabric/v1/tools \
  -H "Content-Type: application/json" \
  -d '{
    "name": "Alarm Correlator",
    "description": "Correlates alarms across network domains",
    "inputParameters": [{"name": "alarm_ids", "type": "array", "required": true}]
  }'
```
