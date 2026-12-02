"""Drive the Network Triaging Agent's proxy_flow `/a2a` endpoint and print
each SSE TaskStatusUpdateEvent frame as it arrives.

Usage:
  python test_a2a_sse.py                          # hit http://127.0.0.1:8086/a2a
  python test_a2a_sse.py http://host:port/a2a     # custom target

Mirrors what the GCP Adapter forwards to the agent: an A2A `message/send`
JSON-RPC envelope with a Task-T NL metadata block on the first part.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path

import httpx

_TMF_ROOT = Path(__file__).resolve().parent.parent
_A2AT_PY = _TMF_ROOT / "A2A-T" / "src" / "python"
if _A2AT_PY.exists() and str(_A2AT_PY) not in sys.path:
    sys.path.insert(0, str(_A2AT_PY))

from a2a_telecom.extension import TASK_T_NL_URI, set_extension_metadata
from a2a_telecom.task_t import (
    EnvironmentalInfo, NetworkDomain, NetworkLayer,
    TargetObject, TaskConstraints, TaskPriority,
    TelecomTask, TelecomTaskType, serialize_telecom_task,
)


def build_a2a_body() -> dict:
    task = TelecomTask(
        task_description=(
            "InvestigateServiceDegradation: BIP-VIDEO-001 breaching "
            "SLA-BIP-VIDEO-PLAT. Backbone hint BACKBONE-TRK-07-segment."
        ),
        target_type=TelecomTaskType.FAULT_MANAGEMENT,
        target_object=TargetObject(
            identifier="BIP-VIDEO-001", object_type="Service",
            attributes={
                "affectedServiceId": "BIP-VIDEO-001",
                "slaProfile": "SLA-BIP-VIDEO-PLAT",
                "backboneHint": "BACKBONE-TRK-07-segment",
                "correlationId": "COMPL-2026-04871",
                "customerId": "ENT-001",
                "kpiBreaches": {"latencyMs": 145, "jitterMs": 18,
                                 "packetLossPct": 0.42, "mos": 2.1,
                                 "throughputMbps": 31},
            },
        ),
        environmental_info=EnvironmentalInfo(
            event_time="2026-05-06T09:00:00Z",
            domains=[NetworkDomain.IP, NetworkDomain.TRANSPORT],
            network_layer=NetworkLayer.NETWORK,
            additional_context={"backboneHint": "BACKBONE-TRK-07-segment",
                                "correlationId": "COMPL-2026-04871"},
        ),
        constraints=TaskConstraints(priority=TaskPriority.HIGH),
    )
    part: dict = {"text": "Investigate service degradation for BIP-VIDEO-001."}
    set_extension_metadata(part, TASK_T_NL_URI, serialize_telecom_task(task))
    return {
        "message": {
            "messageId": "msg-test-1",
            "role": "ROLE_USER",
            "parts": [part],
            "extensions": [TASK_T_NL_URI],
        }
    }


def parse_sse(stream_text: str):
    """Yield (event, data_dict) tuples from an SSE stream."""
    event = None
    data_lines: list[str] = []
    for line in stream_text.splitlines():
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data_lines.append(line[5:].strip())
        elif line == "":
            if data_lines:
                payload = "\n".join(data_lines)
                try:
                    yield event or "message", json.loads(payload)
                except json.JSONDecodeError:
                    yield event or "message", {"raw": payload}
            event = None
            data_lines = []
    if data_lines:
        try:
            yield event or "message", json.loads("\n".join(data_lines))
        except json.JSONDecodeError:
            pass


def _short_state(state: str) -> str:
    """TASK_STATE_WORKING -> WORKING, etc."""
    return state.replace("TASK_STATE_", "")


def _print_frame_compact(idx: int, event: str, payload: dict) -> None:
    status = payload.get("status") or {}
    state = _short_state(status.get("state", "?"))
    metadata = payload.get("metadata") or {}
    phase = metadata.get("phase", "")
    step = metadata.get("step", "")
    sub_agent = metadata.get("subAgent", "")
    msg_parts = (status.get("message") or {}).get("parts") or []
    text = msg_parts[0].get("text", "") if msg_parts else ""

    location = phase or "-"
    if step:
        location += f"/{step}"
    if sub_agent:
        location += f" [{sub_agent}]"

    print(f"  {idx:02d}  {state:10s}  {location}")
    if text:
        # Indent narration under the frame.
        for line in text.splitlines() or [""]:
            print(f"        {line}")


def _parse_flag(args: list[str], flag: str) -> str | None:
    """Pop ``--flag VALUE`` (or ``--flag=VALUE``) from argv and return VALUE."""
    for i, a in enumerate(args):
        if a == flag and i + 1 < len(args):
            value = args[i + 1]
            del args[i:i + 2]
            return value
        if a.startswith(flag + "="):
            value = a[len(flag) + 1:]
            del args[i]
            return value
    return None


class _Tee:
    """File-like object that mirrors every write to multiple streams."""

    def __init__(self, *streams):
        self._streams = streams

    def write(self, data):
        for s in self._streams:
            s.write(data)
            s.flush()
        return len(data)

    def flush(self):
        for s in self._streams:
            s.flush()


def _print_narration_only(idx: int, payload: dict) -> None:
    """Pretty-print just an agent_narration frame as a transcript entry."""
    metadata = payload.get("metadata") or {}
    if metadata.get("step") != "agent_narration":
        return
    sub_agent = metadata.get("subAgent", "?")
    phase = metadata.get("phase", "?")
    msg_parts = (payload.get("status") or {}).get("message", {}).get("parts") or []
    text = msg_parts[0].get("text", "") if msg_parts else ""
    print()
    print(f"--- frame {idx:02d}  {sub_agent} [{phase}] ---")
    print(text)


def main() -> None:
    args = sys.argv[1:]
    verbose = "--verbose" in args
    if verbose:
        args.remove("--verbose")
    narration_only = "--narration-only" in args
    if narration_only:
        args.remove("--narration-only")
    out_path = _parse_flag(args, "--out")
    out_pretty_path = _parse_flag(args, "--out-pretty")
    log_path = _parse_flag(args, "--log")
    target = args[0] if args else \
        os.environ.get("AGENT_A2A_URL", "http://127.0.0.1:8076/a2a")

    # Always persist the raw response frames. If --out wasn't given, default to a
    # timestamped NDJSON file under ./a2a_logs/ so every run is captured.
    if out_path is None:
        log_dir = Path(__file__).resolve().parent / "a2a_logs"
        log_dir.mkdir(exist_ok=True)
        out_path = str(log_dir / datetime.now().strftime(
            "a2a_response-%Y%m%d-%H%M%S.ndjson"))

    body = build_a2a_body()

    log_fh = None
    if log_path:
        log_fh = open(log_path, "w", encoding="utf-8")
        sys.stdout = _Tee(sys.__stdout__, log_fh)

    if narration_only:
        mode = "narration-only (agent_narration frames only)"
    elif verbose:
        mode = "verbose (full JSON per frame)"
    else:
        mode = "compact (one line per frame)"

    print("=" * 78)
    print(f"  POST {target}")
    print(f"  mode    = {mode}")
    if out_path:
        print(f"  --out   = {out_path}   (NDJSON, one frame per line)")
    if out_pretty_path:
        print(f"  --out-pretty = {out_pretty_path}   (pretty JSON array)")
    if log_path:
        print(f"  --log   = {log_path}   (mirror of this terminal output)")
    print("=" * 78)

    out_fh = open(out_path, "w", encoding="utf-8") if out_path else None
    collected: list[dict] = []
    frame_idx = 0
    try:
        with httpx.Client(timeout=600) as client:
            with client.stream("POST", target, json=body,
                                headers={"Content-Type": "application/json",
                                         "A2A-Extensions": TASK_T_NL_URI}) as r:
                r.raise_for_status()
                buffer = ""
                for chunk in r.iter_text():
                    buffer += chunk
                    while "\n\n" in buffer:
                        one, buffer = buffer.split("\n\n", 1)
                        for event, payload in parse_sse(one + "\n\n"):
                            frame_idx += 1
                            record = {"frame": frame_idx, "event": event,
                                      "data": payload}
                            collected.append(record)
                            if out_fh is not None:
                                out_fh.write(json.dumps(record) + "\n")
                                out_fh.flush()  # safe under SIGINT / Ctrl-C
                            if narration_only:
                                _print_narration_only(frame_idx, payload)
                            elif verbose:
                                state = (payload.get("status") or {}).get("state", "?")
                                phase = (payload.get("metadata") or {}).get("phase", "")
                                print("-" * 78)
                                print(f"  FRAME {frame_idx}  event={event}  "
                                      f"state={state}  phase={phase}")
                                print("-" * 78)
                                print(json.dumps(payload, indent=2))
                                print()
                            else:
                                _print_frame_compact(frame_idx, event, payload)
    finally:
        if out_fh is not None:
            out_fh.close()

    if out_pretty_path:
        with open(out_pretty_path, "w", encoding="utf-8") as f:
            json.dump(collected, f, indent=2)

    print()
    print(f"Stream closed after {frame_idx} frame(s).")
    if out_path:
        print(f"NDJSON written to {out_path}  ({frame_idx} lines)")
    if out_pretty_path:
        print(f"Pretty JSON array written to {out_pretty_path}")
    if log_fh is not None:
        sys.stdout = sys.__stdout__
        log_fh.close()
        print(f"Terminal output mirrored to {log_path}")


if __name__ == "__main__":
    main()
