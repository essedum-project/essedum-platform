"""A2A-T Fabric: Agent Fabric implementation.

Provides Fabric server, agent registry, resource/tool catalog,
broker integration, and Fabric-aware A2A client.
"""

from importlib.metadata import PackageNotFoundError, version as _pkg_version

try:
    __version__ = _pkg_version("a2a-telecom")
except PackageNotFoundError:
    __version__ = "0.0.0+dev"
