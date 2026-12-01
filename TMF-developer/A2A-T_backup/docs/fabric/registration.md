# Agent Registration Guide

## Prerequisites
- Agent Card at a well-known URI
- Fabric server URL

## Registration Flow

```mermaid
sequenceDiagram
    participant Agent
    participant Fabric as Agent Fabric
    participant Registry
    participant Broker

    Agent->>Fabric: REGISTER with Agent Card and Fabric profile
    Fabric->>Registry: Validate and store agent profile
    Registry-->>Fabric: agentId and fabricConfig
    Fabric->>Broker: Publish fabric.agent registration event
    Fabric-->>Agent: Registration response with agentId and topics
```

```python
from a2a_fabric.client import FabricClient

fabric_url = "https://agent-fabric-api.boyle-rc.org"
client = FabricClient(fabric_url=fabric_url)

# Build registration message
headers, message = client.build_register_message({
    "name": "My Agent",
    "description": "Wireless domain agent",
    "version": "1.0.0",
    "agentKind": "AGENT_KIND_UTILITY_BASED",
    "deployment": {
        "domain": "NETWORK_DOMAIN_RAN",
        "layer": "NETWORK_LAYER_NETWORK",
        "region": "Dublin",
    },
})

# Send to Fabric (using your HTTP client)
# response = httpx.post(f"{fabric_url}/message:send", headers=headers, json={"message": message})
# The response contains agentId and fabricConfig with broker topics
```

## Updating Agent Profile

```python
# Update operational state or profile data
headers, message = client.build_register_message({
    "agentId": "existing-agent-id",
    "operationalState": "AGENT_OPERATIONAL_STATE_MAINTENANCE",
})
```

## Deregistration

```python
headers, message = client.build_deregister_message("agent-id-to-remove")
```

# Agent Discovery Guide

## Basic Discovery

```mermaid
sequenceDiagram
    participant Client
    participant Fabric as Agent Fabric
    participant Registry

    Client->>Fabric: DISCOVER with optional filters
    Fabric->>Registry: Search by domain, scenario, tags, or query
    Registry-->>Fabric: Matching Agent Cards
    Fabric-->>Client: Discovery result set
```

```python
# Find all agents
headers, message = client.build_discover_message({})
```

## Filtered Discovery

```python
# By domain
headers, message = client.build_discover_message({"domain": "NETWORK_DOMAIN_RAN"})

# By functional scenario
headers, message = client.build_discover_message({"functional_scenario": "FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT"})

# By capability tags
headers, message = client.build_discover_message({"capability_tags": ["fault", "RAN"]})

# Free-text search
headers, message = client.build_discover_message({"query": "wireless fault diagnosis"})

# Combined filters
headers, message = client.build_discover_message({
    "domain": "NETWORK_DOMAIN_RAN",
    "functional_scenario": "FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT",
    "capability_tags": ["fault"],
})
```

## Using Discovery Results

```python
# Response contains matching Agent Cards
# agents = response["task"]["artifacts"][0]["parts"][0]["data"]["agents"]
# for agent in agents:
#     url = agent["supportedInterfaces"][0]["url"]
#     # Now communicate directly with the agent using A2A-T
```
