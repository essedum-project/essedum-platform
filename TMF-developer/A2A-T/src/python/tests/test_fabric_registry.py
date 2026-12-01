"""Unit tests for Fabric-T registry and serialization (#65, #66, #67)."""

import pytest
from a2a_fabric.registry import AgentRegistry
from a2a_fabric.server import FabricServer, FABRIC_REGISTRY_URI
from a2a_fabric.broker import InMemoryBroker, publish_agent_event, FABRIC_TOPIC_AGENT


class TestAgentRegistryCRUD:
    def test_register_and_get(self):
        reg = AgentRegistry()
        aid = reg.register({"name": "Agent1"}, {"agentKind": "AGENT_KIND_UTILITY_BASED"})
        agent = reg.get(aid)
        assert agent is not None
        assert agent.agent_card["name"] == "Agent1"
        assert agent.operational_state == "AGENT_OPERATIONAL_STATE_ACTIVE"

    def test_update(self):
        reg = AgentRegistry()
        aid = reg.register({"name": "Agent1"})
        reg.update(aid, {"operational_state": "AGENT_OPERATIONAL_STATE_MAINTENANCE"})
        assert reg.get_status(aid) == "AGENT_OPERATIONAL_STATE_MAINTENANCE"

    def test_deregister(self):
        reg = AgentRegistry()
        aid = reg.register({"name": "Agent1"})
        reg.deregister(aid)
        assert reg.get(aid) is None

    def test_deregister_nonexistent_raises(self):
        reg = AgentRegistry()
        with pytest.raises(KeyError):
            reg.deregister("nonexistent")

    def test_list_all(self):
        reg = AgentRegistry()
        reg.register({"name": "A1"})
        reg.register({"name": "A2"})
        assert len(reg.list_all()) == 2


class TestAgentDiscovery:
    def setup_method(self):
        self.reg = AgentRegistry()
        self.reg.register(
            {"name": "Wireless Agent", "description": "RAN domain", "skills": [{"tags": ["fault", "RAN"]}]},
            {"agentKind": "AGENT_KIND_UTILITY_BASED", "deployment": {"domain": "NETWORK_DOMAIN_RAN", "layer": "NETWORK_LAYER_NETWORK"}, "functionalScenario": "FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT"},
        )
        self.reg.register(
            {"name": "Transport Agent", "description": "Transport domain", "skills": [{"tags": ["transport"]}]},
            {"agentKind": "AGENT_KIND_MODEL_BASED", "deployment": {"domain": "NETWORK_DOMAIN_TRANSPORT", "layer": "NETWORK_LAYER_NETWORK"}},
        )
        self.reg.register(
            {"name": "Core Agent", "description": "Core network", "skills": [{"tags": ["core", "QoS"]}]},
            {"agentKind": "AGENT_KIND_GOAL_BASED", "deployment": {"domain": "NETWORK_DOMAIN_CORE"}},
        )

    def test_discover_all(self):
        results = self.reg.discover({})
        assert len(results) == 3

    def test_discover_by_domain(self):
        results = self.reg.discover({"domain": "NETWORK_DOMAIN_RAN"})
        assert len(results) == 1
        assert results[0].agent_card["name"] == "Wireless Agent"

    def test_discover_by_kind(self):
        results = self.reg.discover({"agent_kind": "AGENT_KIND_GOAL_BASED"})
        assert len(results) == 1
        assert results[0].agent_card["name"] == "Core Agent"

    def test_discover_by_scenario(self):
        results = self.reg.discover({"functional_scenario": "FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT"})
        assert len(results) == 1

    def test_discover_by_tags(self):
        results = self.reg.discover({"capability_tags": ["fault"]})
        assert len(results) == 1

    def test_discover_by_query(self):
        results = self.reg.discover({"query": "transport"})
        assert len(results) == 1

    def test_discover_combined_filters(self):
        results = self.reg.discover({"domain": "NETWORK_DOMAIN_RAN", "capability_tags": ["fault"]})
        assert len(results) == 1

    def test_discover_no_match(self):
        results = self.reg.discover({"domain": "NETWORK_DOMAIN_IP"})
        assert len(results) == 0


class TestFabricServerRegistration:
    def test_register_flow(self):
        server = FabricServer()
        headers = {"A2A-Extensions": FABRIC_REGISTRY_URI}
        message = {"parts": [{"data": {"name": "Test Agent"}, "metadata": {FABRIC_REGISTRY_URI: {"operationType": "REGISTER"}}}]}
        resp = server.handle_message(headers, message)
        assert resp["task"]["status"]["state"] == "TASK_STATE_COMPLETED"
        data = resp["task"]["artifacts"][0]["parts"][0]["data"]
        assert "agentId" in data
        assert "fabricConfig" in data

    def test_discover_flow(self):
        server = FabricServer()
        # Register first
        headers = {"A2A-Extensions": FABRIC_REGISTRY_URI}
        server.handle_message(headers, {"parts": [{"data": {"name": "A1"}, "metadata": {FABRIC_REGISTRY_URI: {"operationType": "REGISTER"}}}]})
        # Discover
        resp = server.handle_message(headers, {"parts": [{"data": {}, "metadata": {FABRIC_REGISTRY_URI: {"operationType": "DISCOVER"}}}]})
        agents = resp["task"]["artifacts"][0]["parts"][0]["data"]["agents"]
        assert len(agents) == 1

    def test_deregister_flow(self):
        server = FabricServer()
        headers = {"A2A-Extensions": FABRIC_REGISTRY_URI}
        reg_resp = server.handle_message(headers, {"parts": [{"data": {"name": "A1"}, "metadata": {FABRIC_REGISTRY_URI: {"operationType": "REGISTER"}}}]})
        agent_id = reg_resp["task"]["artifacts"][0]["parts"][0]["data"]["agentId"]
        # Deregister
        resp = server.handle_message(headers, {"parts": [{"data": {"agentId": agent_id}, "metadata": {FABRIC_REGISTRY_URI: {"operationType": "DEREGISTER", "agentId": agent_id}}}]})
        assert resp["task"]["status"]["state"] == "TASK_STATE_COMPLETED"


class TestBrokerIntegration:
    def test_registration_publishes_event(self):
        broker = InMemoryBroker()
        received = []
        broker.subscribe([FABRIC_TOPIC_AGENT], lambda t, m: received.append(m))

        server = FabricServer(broker=broker)
        headers = {"A2A-Extensions": FABRIC_REGISTRY_URI}
        server.handle_message(headers, {"parts": [{"data": {"name": "A1"}, "metadata": {FABRIC_REGISTRY_URI: {"operationType": "REGISTER"}}}]})

        assert len(received) == 1
        assert received[0]["eventType"] == "REGISTER"

    def test_deregistration_publishes_event(self):
        broker = InMemoryBroker()
        received = []
        broker.subscribe([FABRIC_TOPIC_AGENT], lambda t, m: received.append(m))

        server = FabricServer(broker=broker)
        headers = {"A2A-Extensions": FABRIC_REGISTRY_URI}
        reg_resp = server.handle_message(headers, {"parts": [{"data": {"name": "A1"}, "metadata": {FABRIC_REGISTRY_URI: {"operationType": "REGISTER"}}}]})
        agent_id = reg_resp["task"]["artifacts"][0]["parts"][0]["data"]["agentId"]

        server.handle_message(headers, {"parts": [{"data": {"agentId": agent_id}, "metadata": {FABRIC_REGISTRY_URI: {"operationType": "DEREGISTER", "agentId": agent_id}}}]})

        assert len(received) == 2
        assert received[1]["eventType"] == "DEREGISTER"
