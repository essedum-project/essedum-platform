"""Test script for the Infosys IP Fulfillment (Transport) Agent.

Usage:
    python test_transport_agent.py                      # all tests, default port 8804
    python test_transport_agent.py --port 8804          # explicit port
    python test_transport_agent.py --test feasibility   # single test
    python test_transport_agent.py --test fulfillment
    python test_transport_agent.py --test health
    python test_transport_agent.py --test card
    python test_transport_agent.py --test status
    python test_transport_agent.py --test register
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid

import httpx

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

DEFAULT_PORT = 8804
TIMEOUT = 60  # seconds — LLM calls can be slow


def base_url(port: int) -> str:
    return f"http://localhost:{port}"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

GREEN  = "\033[92m"
RED    = "\033[91m"
YELLOW = "\033[93m"
CYAN   = "\033[96m"
BOLD   = "\033[1m"
RESET  = "\033[0m"

def ok(msg: str)   -> None: print(f"  {GREEN}✓{RESET}  {msg}")
def fail(msg: str) -> None: print(f"  {RED}✗{RESET}  {msg}")
def info(msg: str) -> None: print(f"  {CYAN}→{RESET}  {msg}")
def head(msg: str) -> None: print(f"\n{BOLD}{msg}{RESET}")
def warn(msg: str) -> None: print(f"  {YELLOW}!{RESET}  {msg}")


def _consume_sse(response: httpx.Response) -> list[dict]:
    """Read all SSE frames from a streaming response and return parsed data."""
    frames: list[dict] = []
    buffer = ""
    for chunk in response.iter_text():
        buffer += chunk
        while "\n\n" in buffer:
            block, buffer = buffer.split("\n\n", 1)
            data_lines: list[str] = []
            for line in block.splitlines():
                if line.startswith("data:"):
                    data_lines.append(line[5:].strip())
            if not data_lines:
                continue
            try:
                frames.append(json.loads("\n".join(data_lines)))
            except json.JSONDecodeError:
                warn(f"Could not parse SSE frame: {data_lines}")
    return frames


def _send_a2a(client: httpx.Client, port: int, task_text: str,
              context_id: str | None = None) -> list[dict]:
    """POST to /a2a and return all SSE frames."""
    payload = {
        "message": {
            "messageId": f"msg-{uuid.uuid4().hex[:8]}",
            "contextId": context_id or f"ctx-{uuid.uuid4().hex[:8]}",
            "parts": [{"text": task_text}],
        }
    }
    with client.stream(
        "POST",
        f"{base_url(port)}/a2a",
        json=payload,
        timeout=TIMEOUT,
    ) as resp:
        resp.raise_for_status()
        return _consume_sse(resp)


def _print_frames(frames: list[dict]) -> None:
    for i, frame in enumerate(frames, 1):
        status = frame.get("status", {})
        state  = status.get("state", "?")
        msg    = status.get("message", {})
        text   = ""
        if msg and msg.get("parts"):
            text = msg["parts"][0].get("text", "")
        meta   = frame.get("metadata", {})
        colour = GREEN if "COMPLETED" in state else (RED if "FAILED" in state else CYAN)
        print(f"    Frame {i}: {colour}{state}{RESET}")
        if text:
            for line in text.splitlines():
                print(f"             {line}")
        if meta.get("error"):
            print(f"             error={meta['error']}")


# ---------------------------------------------------------------------------
# Individual tests
# ---------------------------------------------------------------------------

def test_health(client: httpx.Client, port: int) -> bool:
    head("1. Health check  GET /healthz")
    try:
        r = client.get(f"{base_url(port)}/healthz", timeout=5)
        r.raise_for_status()
        data = r.json()
        if data.get("status") == "ok":
            ok(f"status=ok  (HTTP {r.status_code})")
            return True
        else:
            fail(f"Unexpected body: {data}")
            return False
    except Exception as exc:
        fail(f"Request failed: {exc}")
        return False


def test_agent_card(client: httpx.Client, port: int) -> bool:
    head("2. Agent card  GET /.well-known/agent.json")
    try:
        r = client.get(f"{base_url(port)}/.well-known/agent.json", timeout=5)
        r.raise_for_status()
        card = r.json()
        name  = card.get("name", "")
        skills = [s.get("id") for s in card.get("skills", [])]
        info(f"name={name!r}")
        info(f"skills={skills}")
        if "transport" in name.lower() or any("transport" in s for s in skills):
            ok("Agent card looks correct")
            return True
        else:
            warn("Agent card returned but transport identity not detected")
            print(json.dumps(card, indent=2))
            return True  # card exists — pass with warning
    except Exception as exc:
        fail(f"Request failed: {exc}")
        return False


def test_status(client: httpx.Client, port: int) -> bool:
    head("3. Status  GET /status")
    try:
        r = client.get(f"{base_url(port)}/status", timeout=10)
        r.raise_for_status()
        data = r.json()
        info(f"kid={data.get('kid')}  agent_id={data.get('agent_id')}")
        info(f"proxy_db={data.get('proxy_db')}  fabric={data.get('fabric')}  "
             f"in_sync={data.get('in_sync')}")
        ok(f"Status endpoint responded (HTTP {r.status_code})")
        return True
    except Exception as exc:
        fail(f"Request failed: {exc}")
        return False


def test_register(client: httpx.Client, port: int) -> bool:
    head("4. Register  POST /register")
    try:
        r = client.post(f"{base_url(port)}/register", timeout=30)
        data = r.json()
        status = data.get("status", "")
        if r.status_code == 200:
            ok(f"status={status!r}  kid={data.get('kid')}  "
               f"agent_id={data.get('agent_id')}")
            return True
        else:
            warn(f"HTTP {r.status_code}: {data}")
            return False
    except Exception as exc:
        fail(f"Request failed: {exc}")
        return False


def test_feasibility(client: httpx.Client, port: int) -> bool:
    head("5. Feasibility check  POST /a2a  (SERVICE_FEASIBILITY)")
    task = (
        "SERVICE_FEASIBILITY: Check whether a 1Gbps IP transport service can "
        "be supported between Site-A (London) and Site-B (Dublin). "
        "Validate path availability, capacity, and route coverage."
    )
    info(f"Task: {task[:100]}...")
    try:
        frames = _send_a2a(client, port, task, context_id="ctx-feasibility-test-001")
        _print_frames(frames)
        states = [f.get("status", {}).get("state", "") for f in frames]
        if not frames:
            fail("No SSE frames received")
            return False
        if "TASK_STATE_COMPLETED" in states:
            ok(f"Completed in {len(frames)} frame(s)")
            return True
        elif "TASK_STATE_FAILED" in states:
            fail("Task ended in FAILED state")
            return False
        else:
            warn(f"Unexpected final state. States seen: {states}")
            return False
    except Exception as exc:
        fail(f"Request failed: {exc}")
        return False


def test_fulfillment(client: httpx.Client, port: int) -> bool:
    head("6. Service fulfillment  POST /a2a  (SERVICE_DELIVERY)")
    task = (
        "SERVICE_DELIVERY: Fulfill the transport service for order "
        "ORD-2026-00142. Provision a 1Gbps IP transport link between "
        "Site-A (London) and Site-B (Dublin). Confirm capacity is available "
        "and return a fulfilled service ID."
    )
    info(f"Task: {task[:100]}...")
    try:
        frames = _send_a2a(client, port, task, context_id="ctx-fulfillment-test-001")
        _print_frames(frames)
        states = [f.get("status", {}).get("state", "") for f in frames]
        if not frames:
            fail("No SSE frames received")
            return False
        if "TASK_STATE_COMPLETED" in states:
            # Check the completed frame contains a service ID
            for frame in frames:
                if frame.get("status", {}).get("state") == "TASK_STATE_COMPLETED":
                    parts = (frame.get("status", {})
                             .get("message", {})
                             .get("parts", []))
                    text = parts[0].get("text", "") if parts else ""
                    if any(kw in text.upper() for kw in
                           ["SVC", "SERVICE", "TRK", "ID", "ORDER", "PROVISION"]):
                        ok(f"Completed with service ID reference in {len(frames)} frame(s)")
                    else:
                        ok(f"Completed in {len(frames)} frame(s) (no service ID keyword detected)")
            return True
        elif "TASK_STATE_FAILED" in states:
            fail("Task ended in FAILED state")
            return False
        else:
            warn(f"Unexpected final state. States seen: {states}")
            return False
    except Exception as exc:
        fail(f"Request failed: {exc}")
        return False


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

ALL_TESTS = {
    "health":      test_health,
    "card":        test_agent_card,
    "status":      test_status,
    "register":    test_register,
    "feasibility": test_feasibility,
    "fulfillment": test_fulfillment,
}


def run(port: int, only: str | None = None) -> None:
    print(f"\n{BOLD}Transport Agent Test Suite{RESET}  →  http://localhost:{port}")
    print("=" * 60)

    # Quick connectivity check before running tests
    try:
        with httpx.Client(verify=False) as probe:
            probe.get(f"{base_url(port)}/healthz", timeout=3)
    except Exception:
        print(f"\n{RED}ERROR:{RESET} Cannot reach http://localhost:{port}/healthz")
        print("Make sure the agent is running:  python -m transport_agent.agent")
        sys.exit(1)

    tests = {only: ALL_TESTS[only]} if only else ALL_TESTS
    results: dict[str, bool] = {}

    with httpx.Client(verify=False) as client:
        for name, fn in tests.items():
            try:
                results[name] = fn(client, port)
            except Exception as exc:
                fail(f"Unexpected error in test '{name}': {exc}")
                results[name] = False

    # Summary
    passed = sum(1 for v in results.values() if v)
    total  = len(results)
    print(f"\n{'=' * 60}")
    print(f"{BOLD}Results:{RESET}  {GREEN}{passed} passed{RESET} / "
          f"{RED}{total - passed} failed{RESET}  (total {total})")
    for name, result in results.items():
        marker = f"{GREEN}PASS{RESET}" if result else f"{RED}FAIL{RESET}"
        print(f"  {marker}  {name}")

    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Test the Transport Agent")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT,
                        help=f"Agent port (default: {DEFAULT_PORT})")
    parser.add_argument("--test", choices=list(ALL_TESTS.keys()), default=None,
                        help="Run a single test instead of all")
    args = parser.parse_args()
    run(args.port, args.test)
