"""Agent registry for the Fabric.

Handles agent registration, deregistration, status queries, and
discovery with filtering.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass
class RegisteredAgent:
    """An agent registered with the Fabric."""
    agent_id: str
    agent_card: dict[str, Any]
    fabric_profile: dict[str, Any] | None = None
    operational_state: str = "AGENT_OPERATIONAL_STATE_IDLE"
    registered_at: str = ""


class AgentRegistry:
    """Manages agent registration, discovery, and lifecycle."""

    def __init__(self) -> None:
        self._agents: dict[str, RegisteredAgent] = {}

    def register(
        self,
        agent_card: dict[str, Any],
        fabric_profile: dict[str, Any] | None = None,
    ) -> str:
        """Register a new agent. Returns the assigned agent ID."""
        agent_id = str(uuid.uuid4())
        self._agents[agent_id] = RegisteredAgent(
            agent_id=agent_id,
            agent_card=agent_card,
            fabric_profile=fabric_profile,
            operational_state="AGENT_OPERATIONAL_STATE_ACTIVE",
        )
        return agent_id

    def update(self, agent_id: str, updates: dict[str, Any]) -> None:
        """Update an agent's registration data."""
        agent = self._agents.get(agent_id)
        if agent is None:
            raise KeyError(f"Agent {agent_id} not found")
        if "agent_card" in updates:
            agent.agent_card.update(updates["agent_card"])
        if "fabric_profile" in updates:
            agent.fabric_profile = updates["fabric_profile"]
        if "operational_state" in updates:
            agent.operational_state = updates["operational_state"]

    def deregister(self, agent_id: str) -> None:
        """Remove an agent from the registry."""
        if agent_id not in self._agents:
            raise KeyError(f"Agent {agent_id} not found")
        del self._agents[agent_id]

    def get(self, agent_id: str) -> RegisteredAgent | None:
        """Get an agent by ID."""
        return self._agents.get(agent_id)

    def get_status(self, agent_id: str) -> str:
        """Get an agent's operational state."""
        agent = self._agents.get(agent_id)
        if agent is None:
            raise KeyError(f"Agent {agent_id} not found")
        return agent.operational_state

    def list_all(self) -> list[RegisteredAgent]:
        """List all registered agents."""
        return list(self._agents.values())

    def discover(self, filters: dict[str, Any]) -> list[RegisteredAgent]:
        """Discover agents matching filter criteria.

        Supported filters: domain, layer, agent_kind, functional_scenario,
        capability_tags, query (free-text).
        """
        results = list(self._agents.values())

        domain = filters.get("domain")
        if domain:
            results = [a for a in results if self._match_domain(a, domain)]

        layer = filters.get("layer")
        if layer:
            results = [a for a in results if self._match_layer(a, layer)]

        agent_kind = filters.get("agent_kind")
        if agent_kind:
            results = [a for a in results if self._match_kind(a, agent_kind)]

        scenario = filters.get("functional_scenario")
        if scenario:
            results = [a for a in results if self._match_scenario(a, scenario)]

        tags = filters.get("capability_tags")
        if tags:
            results = [a for a in results if self._match_tags(a, tags)]

        query = filters.get("query")
        if query:
            results = [a for a in results if self._match_query(a, query)]

        return results

    def _get_profile(self, agent: RegisteredAgent) -> dict[str, Any]:
        """Extract Fabric-T profile from agent."""
        return agent.fabric_profile or {}

    def _match_domain(self, agent: RegisteredAgent, domain: str) -> bool:
        profile = self._get_profile(agent)
        deployment = profile.get("deployment", {})
        return deployment.get("domain", "") == domain

    def _match_layer(self, agent: RegisteredAgent, layer: str) -> bool:
        profile = self._get_profile(agent)
        deployment = profile.get("deployment", {})
        return deployment.get("layer", "") == layer

    def _match_kind(self, agent: RegisteredAgent, kind: str) -> bool:
        profile = self._get_profile(agent)
        return profile.get("agentKind", "") == kind

    def _match_scenario(self, agent: RegisteredAgent, scenario: str) -> bool:
        profile = self._get_profile(agent)
        return profile.get("functionalScenario", "") == scenario

    def _match_tags(self, agent: RegisteredAgent, tags: list[str]) -> bool:
        skills = agent.agent_card.get("skills", [])
        agent_tags = set()
        for skill in skills:
            agent_tags.update(skill.get("tags", []))
        return bool(set(tags) & agent_tags)

    def _match_query(self, agent: RegisteredAgent, query: str) -> bool:
        query_lower = query.lower()
        searchable = (
            agent.agent_card.get("name", "")
            + " " + agent.agent_card.get("description", "")
        ).lower()
        return query_lower in searchable
