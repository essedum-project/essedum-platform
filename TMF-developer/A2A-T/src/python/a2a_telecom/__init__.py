"""A2A-T: Agent-to-Agent Protocol for Telecoms Extension.

Reference implementation of the A2A-T telecom extension profiles:
  - Task-T: Telecom task structuring with domain-specific metadata
  - Event-T: Event subscription and notification for network events
  - Negotiation-T: Multi-round negotiation for task clarification
"""

from importlib.metadata import PackageNotFoundError, version as _pkg_version

try:
    __version__ = _pkg_version("a2a-telecom")
except PackageNotFoundError:
    __version__ = "0.0.0+dev"
