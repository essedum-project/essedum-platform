"""A2A-T extension handler for URI registration and metadata parsing.

Manages the A2A-T extension URIs, parses extension metadata from incoming
A2A messages, and serializes extension data into outgoing messages.
"""

from __future__ import annotations

import json
from typing import Any

# ---------------------------------------------------------------------------
# Extension URI constants
# ---------------------------------------------------------------------------

TASK_T_NL_URI = (
    "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1"
)
TASK_T_3GPP_URI = (
    "https://github.com/a2a-t/extensions-telecom/task-t/3gpp-intent/v19"
)
EVENT_T_NL_URI = (
    "https://github.com/a2a-t/extensions-telecom/event-t/nl/v1"
)
EVENT_T_3GPP_URI = (
    "https://github.com/a2a-t/extensions-telecom/event-t/3gpp-intent/v19"
)
NEGOTIATION_T_NL_URI = (
    "https://github.com/a2a-t/extensions-telecom/negotiation-t/nl/v1"
)

ALL_EXTENSION_URIS = frozenset({
    TASK_T_NL_URI,
    TASK_T_3GPP_URI,
    EVENT_T_NL_URI,
    EVENT_T_3GPP_URI,
    NEGOTIATION_T_NL_URI,
})

# Grouped by profile for convenience
TASK_T_URIS = frozenset({TASK_T_NL_URI, TASK_T_3GPP_URI})
EVENT_T_URIS = frozenset({EVENT_T_NL_URI, EVENT_T_3GPP_URI})
NEGOTIATION_T_URIS = frozenset({NEGOTIATION_T_NL_URI})


# ---------------------------------------------------------------------------
# Extension activation (A2A-Extensions HTTP header)
# ---------------------------------------------------------------------------

def get_active_extensions(headers: dict[str, str]) -> set[str]:
    """Parse the ``A2A-Extensions`` HTTP header to determine active profiles.

    The header value is a comma-separated list of extension URIs.

    Args:
        headers: HTTP request/response headers (case-insensitive lookup).

    Returns:
        Set of activated extension URIs that belong to A2A-T.
    """
    raw = ""
    for key, value in headers.items():
        if key.lower() == "a2a-extensions":
            raw = value
            break

    if not raw:
        return set()

    uris = {u.strip() for u in raw.split(",") if u.strip()}
    return uris & ALL_EXTENSION_URIS


def build_extensions_header(uris: set[str] | list[str]) -> str:
    """Build the ``A2A-Extensions`` header value from a set of URIs.

    Args:
        uris: Extension URIs to include in the header.

    Returns:
        Comma-separated header value string.
    """
    return ", ".join(sorted(uris))


# ---------------------------------------------------------------------------
# Metadata parsing / serialization
# ---------------------------------------------------------------------------

def parse_extension_metadata(
    part: dict[str, Any],
    uri: str,
) -> dict[str, Any] | None:
    """Extract and deserialize extension data from an A2A message part.

    Extension data lives in ``part["metadata"][uri]`` as a JSON-compatible
    dict following ProtoJSON conventions (lowerCamelCase fields,
    SCREAMING_SNAKE_CASE enums).

    Args:
        part: An A2A message ``Part`` dict.
        uri: The extension URI to look up.

    Returns:
        The extension metadata dict, or ``None`` if not present.
    """
    metadata = part.get("metadata")
    if not metadata or not isinstance(metadata, dict):
        return None
    return metadata.get(uri)


def set_extension_metadata(
    part: dict[str, Any],
    uri: str,
    data: dict[str, Any],
) -> None:
    """Serialize extension data into an A2A message part's metadata.

    Args:
        part: An A2A message ``Part`` dict (modified in place).
        uri: The extension URI to use as the metadata key.
        data: The extension data dict (ProtoJSON format).
    """
    if "metadata" not in part:
        part["metadata"] = {}
    part["metadata"][uri] = data


# ---------------------------------------------------------------------------
# Extension registration
# ---------------------------------------------------------------------------

def build_agent_extensions(
    uris: set[str] | list[str] | None = None,
) -> list[dict[str, str]]:
    """Build ``AgentExtension`` objects for an A2A Agent Card.

    Args:
        uris: Extension URIs to declare. Defaults to all A2A-T URIs.

    Returns:
        List of ``{"uri": ..., "description": ...}`` dicts suitable for
        ``capabilities.extensions[]`` in an Agent Card.
    """
    if uris is None:
        uris = ALL_EXTENSION_URIS

    descriptions = {
        TASK_T_NL_URI: "A2A-T Task-T profile (natural language mode)",
        TASK_T_3GPP_URI: "A2A-T Task-T profile (3GPP intent mode)",
        EVENT_T_NL_URI: "A2A-T Event-T profile (natural language mode)",
        EVENT_T_3GPP_URI: "A2A-T Event-T profile (3GPP intent mode)",
        NEGOTIATION_T_NL_URI: "A2A-T Negotiation-T profile (natural language mode)",
    }

    return [
        {"uri": uri, "description": descriptions.get(uri, uri)}
        for uri in sorted(uris)
    ]
