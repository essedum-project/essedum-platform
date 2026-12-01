"""Telecom Agent Card builder utility.

Constructs A2A Agent Cards augmented with A2A-T extension declarations
and TelecomAgentProfile metadata.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from a2a_telecom.extension import (
    ALL_EXTENSION_URIS,
    build_agent_extensions,
)
from a2a_telecom.task_t import (
    CollaborationPattern,
    NetworkDomain,
    NetworkLayer,
    _serialize,
)


# ---------------------------------------------------------------------------
# TelecomAgentProfile model (matching a2a_telecom.proto)
# ---------------------------------------------------------------------------

@dataclass
class TelecomAgentProfile:
    """Telecom-specific agent profile for Agent Card metadata."""
    management_domains: list[NetworkDomain] = field(default_factory=list)
    network_layer: NetworkLayer = NetworkLayer.UNSPECIFIED
    vendor: str = ""
    supported_patterns: list[CollaborationPattern] = field(default_factory=list)
    etom_processes: list[str] = field(default_factory=list)
    management_functions_3gpp: list[str] = field(default_factory=list)
    additional_attributes: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Agent Card builder
# ---------------------------------------------------------------------------

def build_agent_card(
    base_card: dict[str, Any],
    profile: TelecomAgentProfile,
    extensions: set[str] | list[str] | None = None,
) -> dict[str, Any]:
    """Build a telecom-enhanced A2A Agent Card.

    Adds A2A-T extension declarations to ``capabilities.extensions[]``
    and includes ``TelecomAgentProfile`` in Agent Card metadata.

    Args:
        base_card: A base A2A Agent Card dict with standard fields
            (name, description, version, skills, etc.).
        profile: The telecom agent profile metadata.
        extensions: Extension URIs to declare. Defaults to all A2A-T URIs.

    Returns:
        The augmented Agent Card dict (modified in place and returned).
    """
    # Ensure capabilities exists
    if "capabilities" not in base_card:
        base_card["capabilities"] = {}

    # Add extension declarations
    ext_objects = build_agent_extensions(extensions)
    existing_exts = base_card["capabilities"].get("extensions", [])
    existing_uris = {e.get("uri") for e in existing_exts}
    for ext in ext_objects:
        if ext["uri"] not in existing_uris:
            existing_exts.append(ext)
    base_card["capabilities"]["extensions"] = existing_exts

    # Add TelecomAgentProfile in metadata
    if "metadata" not in base_card:
        base_card["metadata"] = {}
    base_card["metadata"]["telecomAgentProfile"] = _serialize(profile)

    return base_card


def add_extension(
    card: dict[str, Any],
    uri: str,
    required: bool = False,
) -> dict[str, Any]:
    """Add a single extension declaration to an Agent Card.

    Args:
        card: The Agent Card dict.
        uri: The extension URI to add.
        required: Whether this extension is required for the agent.

    Returns:
        The modified Agent Card dict.
    """
    if "capabilities" not in card:
        card["capabilities"] = {}
    exts = card["capabilities"].get("extensions", [])
    existing_uris = {e.get("uri") for e in exts}
    if uri not in existing_uris:
        ext_entry: dict[str, Any] = {"uri": uri}
        if required:
            ext_entry["required"] = True
        exts.append(ext_entry)
    card["capabilities"]["extensions"] = exts
    return card


def validate_agent_card(card: dict[str, Any]) -> list[str]:
    """Validate telecom-specific Agent Card fields.

    Returns:
        List of validation warnings (empty if valid).
    """
    warnings = []

    if not card.get("name"):
        warnings.append("Agent Card missing 'name'")
    if not card.get("description"):
        warnings.append("Agent Card missing 'description'")

    capabilities = card.get("capabilities", {})
    extensions = capabilities.get("extensions", [])
    if not extensions:
        warnings.append("No A2A-T extensions declared in capabilities")

    metadata = card.get("metadata", {})
    profile = metadata.get("telecomAgentProfile")
    if not profile:
        warnings.append("No TelecomAgentProfile in metadata")
    else:
        if not profile.get("managementDomains"):
            warnings.append("TelecomAgentProfile has no management domains")

    return warnings
