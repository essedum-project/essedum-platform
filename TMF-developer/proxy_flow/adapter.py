"""Adapter — middleman between Server and Agent (mTLS on the north leg).

TWO listeners run in parallel:
  * SOUTH  http://localhost:8500   plain HTTP   used by Agent for /agents
  * NORTH  https://localhost:8501  HTTPS+mTLS   used by Server for delegate

The handler dispatches based on path; each listener enforces its own
transport security so each path is only reachable via the right channel.

When the Adapter calls back upstream to the Server (registration), it
acts as an mTLS client using adapter.cert.pem + adapter.key.pem.
When it forwards a delegated task south to the Agent, it uses plain HTTP.
"""

import json
import ssl
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib import request

sys.path.insert(0, str(Path(__file__).parent))
from jws import sign_agent_card


# Catalyst-issued provider certs from A2A-T/certs/infosys/. The Adapter
# shares the Infosys identity with the Server in this demo — in production
# each party would have its own cert from its own provider.
INFOSYS = Path(r"/home/ubuntu/TMF/A2A-T/certs/infosys")
ADAPTER_CERT = INFOSYS / "intermediate" / "certs" / "infosys.cert.pem"
ADAPTER_KEY  = INFOSYS / "intermediate" / "private" / "infosys.key.pem"
CA_CERT      = Path(r"/home/ubuntu/TMF/proxy_flow/ca-chain.cert.pem")   # intermediate + root concat
INTERMEDIATE_CERT = INFOSYS / "intermediate" / "certs" / "intermediate.cert.pem"

#SERVER_URL = "https://100.88.40.49:8002"
SERVER_URL = "https://agent-fabric-api.boyle-rc.org"


#ADAPTER_HOST = "localhost"
ADAPTER_HOST = "100.88.40.47"
ADAPTER_SOUTH_PORT = 8500
ADAPTER_NORTH_PORT = 8082
ADAPTER_NORTH_URL = f"https://{ADAPTER_HOST}:{ADAPTER_NORTH_PORT}"

# kid -> agent's real URL (set at registration time)
_routes: dict[str, str] = {}


def _client_ssl_context() -> ssl.SSLContext:
    """Outbound mTLS context — Adapter acts as client when calling the Server.

    See server.py for why verify_mode=CERT_NONE: the Server's Infosys cert has
    EKU=clientAuth only, which Python's strict server-purpose check rejects.
    The Server still verifies our client cert (CERT_REQUIRED on inbound), so
    client authentication still works.
    """
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_cert_chain(certfile=str(ADAPTER_CERT), keyfile=str(ADAPTER_KEY))
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _server_ssl_context() -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=str(ADAPTER_CERT), keyfile=str(ADAPTER_KEY))
    ctx.load_verify_locations(cafile=str(CA_CERT))
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


_CLIENT_CTX = _client_ssl_context()


def _proxy_post_json(url: str, body: dict, extra_headers: dict | None = None) -> dict:
    data = json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if extra_headers:
        headers.update(extra_headers)
    print(f"[ADAPTER] -> Server POST {url}  ({len(data)} bytes) payload:")
    print(json.dumps(body, indent=2))
    req = request.Request(url, data=data, headers=headers, method="POST")
    with request.urlopen(req, timeout=15, context=_CLIENT_CTX) as resp:
        raw = resp.read()
    return json.loads(raw or b"{}")


class AdapterHandler(BaseHTTPRequestHandler):
    leg: str = "?"  # set by the listener (south / north)

    def _peer_cn(self) -> str:
        if not isinstance(self.connection, ssl.SSLSocket):
            return "(plain HTTP)"
        cert = self.connection.getpeercert()
        if not cert:
            return "?"
        for tup in cert.get("subject", ()):
            for k, v in tup:
                if k == "commonName":
                    return v
        return "?"

    def _read(self) -> dict:
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def _reply_json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/openapi.yaml":
            spec_path = Path(__file__).parent / "openapi-adapter.yaml"
            try:
                data = spec_path.read_bytes()
            except FileNotFoundError:
                return self._reply_json(404, {"error": "openapi spec not found"})
            self.send_response(200)
            self.send_header("Content-Type", "application/yaml; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_response(404); self.end_headers()

    def do_POST(self):
        path = self.path
        leg = self.leg
        peer = self._peer_cn()

        if path == "/agents":
            if leg != "south":
                return self._reply_json(404, {"error": "/agents is only served on the south HTTP listener"})
            body = self._read()
            agent_card = body.get("agent_card", {})
            try:
                agent_url = agent_card["supportedInterfaces"][0]["url"]
            except (KeyError, IndexError):
                return self._reply_json(400, {"error": "agent_card.supportedInterfaces missing"})

            print(f"[ADAPTER-S] <- Agent    REGISTER  agent_url={agent_url}")
            agent_card["supportedInterfaces"][0]["url"] = ADAPTER_NORTH_URL
            if "fabric_profile" in body and "deployment" in body["fabric_profile"]:
                body["fabric_profile"]["deployment"]["url"] = ADAPTER_NORTH_URL

            agent_card["signatures"] = [sign_agent_card(
                agent_card, ADAPTER_CERT, ADAPTER_KEY,
                chain_paths=[INTERMEDIATE_CERT],
            )]
            body["agent_card"] = agent_card
            print(f"[ADAPTER-S]            JWS-signed agent_card (RS256, x5c=leaf+intermediate)")

            print(f"[ADAPTER-S] -> Server   REGISTER  via mTLS  (URL swapped to {ADAPTER_NORTH_URL})")
            try:
                resp = _proxy_post_json(f"{SERVER_URL}/agents", body)
            except Exception as exc:
                return self._reply_json(502, {"error": f"server unreachable: {exc}"})

            kid = resp.get("kid", "")
            if kid:
                _routes[kid] = agent_url
                print(f"[ADAPTER-S]                  routing  kid={kid} -> {agent_url}")
            return self._reply_json(200, resp)

        if path.startswith("/a2a/") and path.endswith("/message:send"):
            if leg != "north":
                return self._reply_json(404, {"error": "/a2a is only served on the north mTLS listener"})
            kid = path.split("/")[2]
            agent_url = _routes.get(kid)
            if not agent_url:
                return self._reply_json(404, {"error": f"unknown kid {kid}"})

            body = self._read()
            print(f"[ADAPTER-N] <- Server (mTLS, peer={peer})  DELEGATE  kid={kid}")
            _fwd_bytes = json.dumps(body).encode("utf-8")
            print(f"[ADAPTER-N] -> Agent POST {agent_url}/a2a  ({len(_fwd_bytes)} bytes) payload:")
            print(json.dumps(body, indent=2))

            forward = request.Request(
                f"{agent_url}/a2a",
                data=_fwd_bytes,
                headers={
                    "Content-Type": "application/json",
                    "X-Sender-Kid": self.headers.get("X-Sender-Kid", ""),
                },
                method="POST",
            )
            try:
                upstream = request.urlopen(forward, timeout=30)
            except Exception as exc:
                return self._reply_json(502, {"error": f"agent unreachable: {exc}"})

            self.send_response(upstream.status)
            self.send_header("Content-Type", upstream.headers.get("Content-Type", "text/event-stream"))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()

            try:
                for raw_line in upstream:
                    decoded = raw_line.decode("utf-8", errors="replace").rstrip()
                    if decoded.startswith("data:"):
                        try:
                            ev = json.loads(decoded[5:].strip())
                            # TaskStatusUpdateEvent shape: status.state + nested message
                            state = (ev.get("status") or {}).get("state", "?")
                            msg_obj = (ev.get("status") or {}).get("message") or {}
                            txt_parts = msg_obj.get("parts") or [{}]
                            txt = txt_parts[0].get("text", "")
                            print(
                                f"[ADAPTER-N] <- Agent (stream)  "
                                f"state={state:22s} text={txt!r}"
                            )
                            print(f"[ADAPTER-N] -> Server (stream) relaying status-update payload:")
                            print(json.dumps(ev, indent=2))
                        except json.JSONDecodeError:
                            pass
                    self.wfile.write(raw_line)
                    self.wfile.flush()
            finally:
                upstream.close()
            return

        self._reply_json(404, {"error": "not found"})

    def log_message(self, fmt, *args):
        pass


def _make_handler(leg_name: str) -> type[AdapterHandler]:
    return type(f"AdapterHandler_{leg_name}", (AdapterHandler,), {"leg": leg_name})


def _run_south():
    handler = _make_handler("south")
    server = ThreadingHTTPServer((ADAPTER_HOST, ADAPTER_SOUTH_PORT), handler)
    print(f"[ADAPTER-S] Listening on http://{ADAPTER_HOST}:{ADAPTER_SOUTH_PORT}  (plain HTTP, Agent traffic)")
    server.serve_forever()


def _run_north():
    handler = _make_handler("north")
    server = ThreadingHTTPServer((ADAPTER_HOST, ADAPTER_NORTH_PORT), handler)
    server.socket = _server_ssl_context().wrap_socket(server.socket, server_side=True)
    print(f"[ADAPTER-N] Listening on https://{ADAPTER_HOST}:{ADAPTER_NORTH_PORT}  (mTLS required, Server traffic)")
    server.serve_forever()


def main():
    threading.Thread(target=_run_south, daemon=True).start()
    try:
        _run_north()
    except KeyboardInterrupt:
        print("\n[ADAPTER] shutting down")


if __name__ == "__main__":
    main()
