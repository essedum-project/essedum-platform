"""End-to-end demo driver.

Simulates the Infovista Service Assurance Agent sending an A2A-T
`InvestigateServiceDegradation` Task-T message to the Network Triaging Agent.
The Triaging Agent then orchestrates the RCA and Remediation sub-agents.

Run AFTER starting:
  - mcp_server          (port 8800)
  - triaging_agent      (port 8086)
  - rca_agent           (port 8802)
  - remediation_agent   (port 8803)

Usage:
  python run_demo.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import httpx

_AGENTS_ROOT = Path(__file__).resolve().parent
if str(_AGENTS_ROOT) not in sys.path:
    sys.path.insert(0, str(_AGENTS_ROOT))

_TMF_ROOT = _AGENTS_ROOT.parent
_A2AT_PY = _TMF_ROOT / "A2A-T" / "src" / "python"
if _A2AT_PY.exists() and str(_A2AT_PY) not in sys.path:
    sys.path.insert(0, str(_A2AT_PY))

from a2a_telecom.extension import TASK_T_NL_URI, set_extension_metadata  # noqa: E402
from a2a_telecom.task_t import (  # noqa: E402
    EnvironmentalInfo,
    NetworkDomain,
    NetworkLayer,
    TargetObject,
    TaskConstraints,
    TaskPriority,
    TelecomTask,
    TelecomTaskType,
    serialize_telecom_task,
)


TRIAGING_URL = os.environ.get("TRIAGING_AGENT_URL", "http://127.0.0.1:8086")


def build_a2a_request() -> dict:
    """Construct the A2A-T Task-T message that Infovista's Service Assurance
    Agent would dispatch across the IG1250 boundary."""
    task = TelecomTask(
        task_description=(
            "InvestigateServiceDegradation: Contoso Manufacturing BIP-VIDEO-001 "
            "breaching SLA-BIP-VIDEO-PLAT. 6 of 7 KPIs in breach. Backbone hint "
            "BACKBONE-TRK-07-segment. 10 customers impacted regionally."
        ),
        target_type=TelecomTaskType.FAULT_MANAGEMENT,
        target_object=TargetObject(
            identifier="BIP-VIDEO-001",
            object_type="Service",
            description="Broadband IP Video conferencing service",
            attributes={
                "affectedServiceId": "BIP-VIDEO-001",
                "slaProfile": "SLA-BIP-VIDEO-PLAT",
                "backboneHint": "BACKBONE-TRK-07-segment",
                "correlationId": "COMPL-2026-04871",
                "customerId": "ENT-001",
                "kpiBreaches": {
                    "latencyMs": 145,
                    "jitterMs": 18,
                    "packetLossPct": 0.42,
                    "mos": 2.1,
                    "throughputMbps": 31,
                },
                "impactScope": "10 enterprise/voice customers",
                "networkDomain": "IP/MPLS",
            },
        ),
        environmental_info=EnvironmentalInfo(
            event_time="2026-05-06T09:00:00Z",
            domains=[NetworkDomain.IP, NetworkDomain.TRANSPORT],
            network_layer=NetworkLayer.NETWORK,
        ),
        constraints=TaskConstraints(priority=TaskPriority.HIGH,
                                     time_limit="PT4H"),
    )

    part: dict = {
        "text": ("Investigate service degradation for BIP-VIDEO-001 "
                  "(P1 CRITICAL).")
    }
    set_extension_metadata(part, TASK_T_NL_URI, serialize_telecom_task(task))
    return {
        "message": {
            "role": "user",
            "parts": [part],
        }
    }


def _parse_sse_block(block: str):
    """Parse one `event: <type>\\ndata: <json>` SSE block into (event, data)."""
    event = "message"
    data_lines = []
    for line in block.splitlines():
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].strip())
    if not data_lines:
        return event, None
    try:
        return event, json.loads("\n".join(data_lines))
    except json.JSONDecodeError:
        return event, None


async def main() -> None:
    payload = build_a2a_request()

    print("=" * 78)
    print("  Infovista -> Infosys  (A2A-T `InvestigateServiceDegradation`)")
    print("=" * 78)
    print(json.dumps(payload, indent=2))
    print()
    print("=" * 78)
    print(f"  Streaming from {TRIAGING_URL}/a2a/message")
    print("=" * 78)

    idx = 0
    async with httpx.AsyncClient(timeout=600) as client:
        async with client.stream(
            "POST",
            f"{TRIAGING_URL}/a2a/message",
            json=payload,
            headers={
                "A2A-Extensions": TASK_T_NL_URI,
                "Content-Type": "application/json",
            },
        ) as r:
            r.raise_for_status()
            buffer = ""
            async for chunk in r.aiter_text():
                buffer += chunk
                while "\n\n" in buffer:
                    block, buffer = buffer.split("\n\n", 1)
                    _event, payload_frame = _parse_sse_block(block)
                    if payload_frame is None:
                        continue
                    idx += 1
                    status = payload_frame.get("status") or {}
                    state = status.get("state", "?").replace("TASK_STATE_", "")
                    meta = payload_frame.get("metadata") or {}
                    loc = meta.get("phase", "-")
                    if meta.get("step"):
                        loc += f"/{meta['step']}"
                    msg_parts = (status.get("message") or {}).get("parts") or []
                    text = msg_parts[0].get("text", "") if msg_parts else ""
                    print(f"  {idx:02d}  {state:10s}  {loc}")
                    if text:
                        print(f"        {text}")

    print()
    print(f"Stream closed after {idx} frame(s).")


if __name__ == "__main__":
    asyncio.run(main())
