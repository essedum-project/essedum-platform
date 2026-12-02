"""Example Fabric server deployment.

Demonstrates starting a Fabric A2A server with registry, catalog,
and in-memory broker. Run this, then use the client examples to
register agents and discover them.
"""

import json

from a2a_fabric.server import FabricServer, FABRIC_REGISTRY_URI, FABRIC_CATALOG_URI
from a2a_fabric.broker import InMemoryBroker, FABRIC_TOPIC_AGENT


def main():
    # Set up broker with event logging
    broker = InMemoryBroker()
    broker.subscribe(
        [FABRIC_TOPIC_AGENT],
        lambda topic, msg: print(f"[BROKER] {topic}: {json.dumps(msg)}"),
    )

    server = FabricServer(broker=broker)
    print("=== Fabric Server Started ===\n")

    # Register wireless agent
    print("--- Registering Wireless Agent ---")
    resp = server.handle_message(
        {"A2A-Extensions": FABRIC_REGISTRY_URI},
        {"parts": [{
            "data": {
                "name": "Wireless Domain Agent",
                "description": "Manages RAN domain",
                "skills": [{"id": "fault-mgmt", "name": "Fault Management", "tags": ["fault", "RAN"]}],
            },
            "metadata": {FABRIC_REGISTRY_URI: {"operationType": "REGISTER"}},
        }]},
    )
    wireless_id = resp["task"]["artifacts"][0]["parts"][0]["data"]["agentId"]
    print(f"Registered: {wireless_id}")
    server.registry.update(wireless_id, {"fabric_profile": {
        "agentKind": "AGENT_KIND_UTILITY_BASED",
        "deployment": {"domain": "NETWORK_DOMAIN_RAN", "layer": "NETWORK_LAYER_NETWORK", "region": "Dublin"},
        "functionalScenario": "FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT",
    }})

    # Register transport agent
    print("\n--- Registering Transport Agent ---")
    resp = server.handle_message(
        {"A2A-Extensions": FABRIC_REGISTRY_URI},
        {"parts": [{
            "data": {
                "name": "Transport Domain Agent",
                "description": "Manages transport/backhaul",
                "skills": [{"id": "path-compute", "name": "Path Computation", "tags": ["transport", "routing"]}],
            },
            "metadata": {FABRIC_REGISTRY_URI: {"operationType": "REGISTER"}},
        }]},
    )
    transport_id = resp["task"]["artifacts"][0]["parts"][0]["data"]["agentId"]
    print(f"Registered: {transport_id}")
    server.registry.update(transport_id, {"fabric_profile": {
        "agentKind": "AGENT_KIND_MODEL_BASED",
        "deployment": {"domain": "NETWORK_DOMAIN_TRANSPORT"},
    }})

    # Discover agents
    print("\n--- Discovering RAN Agents ---")
    resp = server.handle_message(
        {"A2A-Extensions": FABRIC_REGISTRY_URI},
        {"parts": [{
            "data": {"domain": "NETWORK_DOMAIN_RAN"},
            "metadata": {FABRIC_REGISTRY_URI: {"operationType": "DISCOVER"}},
        }]},
    )
    agents = resp["task"]["artifacts"][0]["parts"][0]["data"]["agents"]
    print(f"Found {len(agents)} agent(s):")
    for a in agents:
        print(f"  - {a['name']}")

    # Add a tool to catalog
    print("\n--- Adding Tool to Catalog ---")
    resp = server.handle_message(
        {"A2A-Extensions": FABRIC_CATALOG_URI},
        {"parts": [{
            "data": {"name": "Alarm Correlator", "description": "Correlates alarms across domains"},
            "metadata": {FABRIC_CATALOG_URI: {"operationType": "ADD_TOOL"}},
        }]},
    )
    print(f"Tool added: {resp['task']['artifacts'][0]['parts'][0]['data']}")

    print("\n=== Fabric Server Demo Complete ===")


if __name__ == "__main__":
    main()
