"""Deregister the Infosys IP Fulfillment (Transport) Agent.

Usage:
    python deregister_transport_agent.py
    python deregister_transport_agent.py --port 8804
"""
import argparse
import httpx

DEFAULT_PORT = 8804


def main(port: int) -> None:
    url = f"http://localhost:{port}/deregister"
    print(f"Deregistering transport agent at {url} ...")

    try:
        r = httpx.post(url, timeout=30)
    except httpx.ConnectError:
        print(f"ERROR: Could not connect to http://localhost:{port}")
        print("Is the agent running?")
        return

    data = r.json()

    if r.status_code == 200 and data.get("status") == "deregistered":
        print(f"  Deregistered successfully")
        print(f"  kid      : {data.get('kid')}")
        print(f"  agent_id : {data.get('agent_id')}")
        print(f"  fabric   : {data.get('fabric')}")
    elif r.status_code == 409:
        print(f"  Not registered (no active kid/agent_id in memory)")
    else:
        print(f"  Unexpected response HTTP {r.status_code}: {data}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    main(args.port)
