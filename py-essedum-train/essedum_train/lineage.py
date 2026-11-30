"""Lineage events. Users never write these by hand; the SDK emits them at checkpoint,
cache-hit and evaluation points, and ICIP de-duplicates nodes on (kind, ref)."""
import uuid
from typing import Any, Dict, List


def node(kind: str, ref: str, **attributes: Any) -> Dict[str, Any]:
    return {"kind": kind, "ref": str(ref), "attributes": attributes}


def _key(n: Dict[str, Any]) -> str:
    return f"{n['kind']}:{n['ref']}"


def edge(src: Dict[str, Any], dst: Dict[str, Any], relation: str) -> Dict[str, str]:
    return {"from": _key(src), "to": _key(dst), "relation": relation}


def emit(events: Any, nodes: List[Dict[str, Any]], edges: List[Dict[str, str]]) -> None:
    events.post("LINEAGE", {"nodes": nodes, "edges": edges},
                key=events.key("lineage", uuid.uuid4().hex))
