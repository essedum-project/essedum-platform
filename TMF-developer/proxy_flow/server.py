"""Server (Agent Fabric stub) â€” HTTPS + mTLS variant for the proxy flow.

Listens on https://0.0.0.0:8000 and requires the caller to present a
client cert signed by CA_CERT. When forwarding a delegated task it uses
its own mTLS cert toward the GCP HTTPS LB that fronts the Adapter.

All paths are env-driven so the same file works on Windows (dev) and on
the GCP VM:

  TLS_CERT       Path to server/client leaf cert PEM (default ~/TMF/infosys.cert.pem)
  TLS_KEY        Path to private key PEM            (default ~/TMF/infosys.key.pem)
  CA_CHAIN       Path to CA chain (intermediate+root) for verifying inbound
                 client certs and signed-card verification
                 (default ~/TMF/ca-chain.cert.pem)
  LB_BASE_URL    Adapter URL fronted by GCP LB
                 (default https://35-241-11-120.nip.io)
  ADAPTER_PATH   Path on the LB that triggers the streaming response
                 (default /message:send â€” matches current Pattern-A adapter)
  SERVER_PORT    Listen port (default 8000)

Endpoints (mTLS required on inbound):
  POST /agents                       Adapter registers an agent here (signed card)
  POST /a2a/{kid}/message:send       Forward task to Adapter via LB and pipe SSE back
"""

import json
import os
import ssl
import sys
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib import request

sys.path.insert(0, str(Path(__file__).parent))
from jws import verify_signed_card


def _p(envvar: str, default: str) -> Path:
    return Path(os.path.expanduser(os.environ.get(envvar, default)))


SERVER_CERT = _p("TLS_CERT",  "~/TMF/infosys.cert.pem")
SERVER_KEY  = _p("TLS_KEY",   "~/TMF/infosys.key.pem")
CA_CERT     = _p("CA_CHAIN",  "~/TMF/ca-chain.cert.pem")

LB_BASE_URL  = os.environ.get("LB_BASE_URL", "https://35-241-11-120.nip.io").rstrip("/")
ADAPTER_PATH = os.environ.get("ADAPTER_PATH", "/message:send")
SERVER_PORT  = int(os.environ.get("SERVER_PORT", "8000"))

FABRIC_REGISTRY_URI = "https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1"

_registry: dict[str, dict] = {}


def _kid_from(card: dict) -> str:
    org = card.get("provider", {}).get("organization", "unknown").lower().replace(" ", "-")
    name = card.get("name", "agent").lower().replace(" ", "-")
    return f"{org}--{name}-{uuid.uuid4().hex[:8]}"


def _client_ssl_context() -> ssl.SSLContext:
    """Outbound mTLS context â€” Server acts as client when calling the Adapter via the LB.

    verify_mode=CERT_REQUIRED with the system trust store works because the LB
    presents a Google-issued (WR3) public cert. We additionally present our own
    Infosys cert so the LB's mTLS policy accepts us.
    """
    ctx = ssl.create_default_context()
    ctx.load_cert_chain(certfile=str(SERVER_CERT), keyfile=str(SERVER_KEY))
    return ctx


_CLIENT_CTX = _client_ssl_context()


class ServerHandler(BaseHTTPRequestHandler):
    def _peer_cn(self) -> str:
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
            spec_path = Path(__file__).parent / "openapi-server.yaml"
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
        peer = self._peer_cn()

        if path == "/agents":
            body = self._read()
            card = body["agent_card"]

            ok, reason = verify_signed_card(card, CA_CERT)
            if not ok:
                print(f"[SERVER]  REGISTER REJECTED  peer={peer}  reason={reason}")
                return self._reply_json(400, {"detail": "signature_invalid", "reason": reason})

            url = card["supportedInterfaces"][0]["url"]
            kid = _kid_from(card)
            _registry[kid] = {"url": url, "card": card}
            print(f"[SERVER]  REGISTER  peer={peer}  kid={kid}  via={url}  jws=OK")
            return self._reply_json(200, {"kid": kid, "agent_id": kid})

        if path.startswith("/a2a/") and path.endswith("/message:send"):
            kid = path.split("/")[2]
            # In demo mode we don't strictly require prior registration —
            # all traffic is forwarded to the LB which routes to the agent.
            entry = _registry.get(kid, {"url": LB_BASE_URL})

            body = self._read()
            # Spec-correct Pattern A path: /a2a/{agentKey}/message:send
            forward_url = f"{LB_BASE_URL}/a2a/{kid}/message:send"
            _fwd_bytes = json.dumps(body).encode("utf-8")
            print(f"[SERVER]  DELEGATE  peer={peer}  kid={kid}  -> {forward_url}")
            print(f"[SERVER]  -> Adapter POST {forward_url}  ({len(_fwd_bytes)} bytes) payload:")
            print(json.dumps(body, indent=2))

            forward = request.Request(
                forward_url,
                data=_fwd_bytes,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "A2A-Extensions": self.headers.get("A2A-Extensions", ""),
                },
                method="POST",
            )
            try:
                # Pattern A: agent may take several minutes (Claude tool calls,
                # multi-phase orchestration). Use a long ceiling.
                upstream = request.urlopen(forward, timeout=900, context=_CLIENT_CTX)
            except Exception as exc:
                print(f"[SERVER]  FORWARD FAILED  {exc}")
                return self._reply_json(502, {"error": str(exc)})

            # Pattern A returns a single JSON Task — buffer + relay verbatim.
            resp_body = upstream.read()
            ctype = upstream.headers.get("Content-Type", "application/json")
            try:
                parsed = json.loads(resp_body)
                state = (((parsed.get("task") or {}).get("status") or {})
                         .get("state", "?"))
                print(f"[SERVER]  <- Adapter (Task) state={state}")
            except json.JSONDecodeError:
                print(f"[SERVER]  <- Adapter non-JSON response ({len(resp_body)} bytes)")

            self.send_response(upstream.status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(resp_body)))
            self.end_headers()
            self.wfile.write(resp_body)
            upstream.close()
            return

        if path.startswith("/a2a/") and path.endswith("/message:stream"):
            kid = path.split("/")[2]
            body = self._read()
            forward_url = f"{LB_BASE_URL}/a2a/{kid}/message:stream"
            _fwd_bytes = json.dumps(body).encode("utf-8")
            print(f"[SERVER]  STREAM    peer={peer}  kid={kid}  -> {forward_url}")
            print(f"[SERVER]  -> Adapter POST {forward_url}  ({len(_fwd_bytes)} bytes) payload:")
            print(json.dumps(body, indent=2))

            forward = request.Request(
                forward_url,
                data=_fwd_bytes,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                    "A2A-Extensions": self.headers.get("A2A-Extensions", ""),
                },
                method="POST",
            )
            try:
                # Pattern B: open stream stays alive for the full agent run.
                upstream = request.urlopen(forward, timeout=900, context=_CLIENT_CTX)
            except Exception as exc:
                print(f"[SERVER]  FORWARD FAILED  {exc}")
                return self._reply_json(502, {"error": str(exc)})

            # Pattern B — relay SSE stream verbatim, line by line.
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
                            kind = next(iter(ev), "?")
                            print(f"[SERVER]  <- Adapter (stream) kind={kind}")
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


def _server_ssl_context() -> ssl.SSLContext:
    """Inbound mTLS context â€” Server acts as server, requires client cert."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(certfile=str(SERVER_CERT), keyfile=str(SERVER_KEY))
    ctx.load_verify_locations(cafile=str(CA_CERT))
    ctx.verify_mode = ssl.CERT_REQUIRED
    return ctx


def main():
    server = ThreadingHTTPServer(("0.0.0.0", SERVER_PORT), ServerHandler)
    server.socket = _server_ssl_context().wrap_socket(server.socket, server_side=True)
    print(f"[SERVER]  Listening on https://0.0.0.0:{SERVER_PORT}  (mTLS required)")
    print(f"[SERVER]  CERT={SERVER_CERT}  KEY={SERVER_KEY}  CA={CA_CERT}")
    print(f"[SERVER]  Forwarding /a2a/<kid>/message:send -> {LB_BASE_URL}/a2a/<kid>/message:send")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[SERVER]  shutting down")


if __name__ == "__main__":
    main()

