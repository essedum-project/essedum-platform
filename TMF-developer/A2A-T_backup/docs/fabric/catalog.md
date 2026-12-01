# Resource/Tool/LLM Catalog Guide

## Adding Resources

```python
from a2a_fabric.catalog import FabricCatalog

catalog = FabricCatalog()
rid = catalog.add_resource({
    "name": "Network Topology DB",
    "description": "Graph database of network topology",
    "uri": "neo4j://topology.internal:7687",
    "mime_type": "application/json",
})
```

## Adding Tools

```python
tid = catalog.add_tool({
    "name": "Alarm Correlator",
    "description": "Correlates alarms across network domains",
    "input_parameters": [
        {"name": "alarm_ids", "type": "array", "required": True},
        {"name": "time_window", "type": "string", "required": False, "default_value": "PT1H"},
    ],
    "output_schema": {"format": "application/json"},
})
```

## Adding LLMs

```python
mid = catalog.add_llm({
    "modelName": "ollama/qwen3:32b",
    "accessMode": "LLM_ACCESS_MODE_INTERNAL_SERVICE",
    "url": "http://llm-service.internal:11434",
})
```

## Querying the Catalog

```python
resources = catalog.list_resources()
tools = catalog.list_tools()
llms = catalog.list_llms()

# Get by ID
resource = catalog.get_resource(rid)
tool = catalog.get_tool(tid)
```

# Broker Integration Guide

```mermaid
flowchart LR
    updates["Fabric state changes<br/>agents, tools, resources, LLMs"]
    broker["Broker fan-out<br/>Kafka/MQTT topics"]
    agents["All interested agents"]
    targeted["Targeted telecom events"]
    eventT["A2A Event-T<br/>condition-based subscription"]
    subscriber["Subscribed agent or task"]

    updates --> broker --> agents
    targeted --> eventT --> subscriber
```

## Broker Topics

| Topic | Content |
|-------|---------|
| `fabric.agent` | Agent registration/deregistration |
| `fabric.tool` | Tool catalog updates |
| `fabric.resource` | Resource catalog updates |
| `fabric.model` | LLM locator updates |

## Using the In-Memory Broker (Testing)

```python
from a2a_fabric.broker import InMemoryBroker

broker = InMemoryBroker()
broker.subscribe(["fabric.agent"], lambda topic, msg: print(f"Event: {msg}"))
broker.publish("fabric.agent", {"eventType": "REGISTER", "agentId": "123"})
```

## Kafka Setup

```python
from a2a_fabric.broker import KafkaBroker

broker = KafkaBroker(bootstrap_servers="kafka.fabric.example.com:9092")
broker.publish("fabric.agent", {"eventType": "REGISTER", "agentId": "123"})
```

## MQTT Setup

```python
from a2a_fabric.broker import MQTTBroker

broker = MQTTBroker(host="mqtt.fabric.example.com", port=1883)
broker.publish("fabric.agent", {"eventType": "REGISTER", "agentId": "123"})
```

## When to Use Broker vs Event-T

| Scenario | Use |
|----------|-----|
| Fabric-wide agent announcements | Broker (`fabric.agent`) |
| Catalog updates to all agents | Broker (`fabric.tool`, etc.) |
| Targeted event subscriptions | A2A Event-T |
| Condition-based telecom events | A2A Event-T |
| High-frequency metrics streams | Broker |
| Task-integrated notifications | A2A Event-T |
