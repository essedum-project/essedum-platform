"""End-to-end scenario test: Cross-domain fault management with Fabric + A2A-T (#69)."""

import base64
import json
import random
import re
import ssl
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib import error, request
from urllib.parse import urlparse
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.serialization import Encoding

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_PYTHON = _REPO_ROOT / "src" / "python"
if str(_SRC_PYTHON) not in sys.path:
    sys.path.insert(0, str(_SRC_PYTHON))

from a2a_telecom.task_t import (
    TelecomTask,
    TelecomTaskType,
    TaskConstraints,
    TaskPriority,
    serialize_telecom_task,
)
from a2a_telecom.extension import TASK_T_NL_URI, set_extension_metadata, parse_extension_metadata


FABRIC_API_BASE_URL = "https://agent-fabric-api.boyle-rc.org/"
FABRIC_REGISTRY_URI = "https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1"
INTERMEDIATE_CERT_PATH = "/opt/ca/intermediate/certs/intermediate.cert.pem"

_AGENT_HOST = "http://agent.boyle-rc.org"
_PORT_MIN = 50001
_PORT_MAX = 59999
_PORT_JITTER_MAX = 100

_PROVIDERS = [
    {
        "name": "Wireless Agent",
        "domain": "NETWORK_DOMAIN_RAN",
        "scenario": "FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT",
        "organization": "Test-Provider-1",
        "cert": "/opt/ca/intermediate/certs/Test-Provider-1.cert.pem",
        "key": "/opt/ca/intermediate/private/Test-Provider-1.key.pem",
    },
    {
        "name": "Transport Agent",
        "domain": "NETWORK_DOMAIN_TRANSPORT",
        "scenario": "FUNCTIONAL_SCENARIO_SERVICE_PROVISIONING",
        "organization": "Test-Provider-2",
        "cert": "/opt/ca/intermediate/certs/Test-Provider-2.cert.pem",
        "key": "/opt/ca/intermediate/private/Test-Provider-2.key.pem",
    },
    {
        "name": "Core Agent",
        "domain": "NETWORK_DOMAIN_CORE",
        "scenario": "FUNCTIONAL_SCENARIO_SERVICE_ASSURANCE",
        "organization": "Test-Provider-3",
        "cert": "/opt/ca/intermediate/certs/Test-Provider-3.cert.pem",
        "key": "/opt/ca/intermediate/private/Test-Provider-3.key.pem",
    },
]

_LIVE_INFRA_AVAILABLE = Path(INTERMEDIATE_CERT_PATH).exists() and all(
    Path(p["cert"]).exists() and Path(p["key"]).exists() for p in _PROVIDERS
)


class FabricE2EError(RuntimeError):
    """Raised when the standalone Fabric E2E scenario fails."""


def _fail(message: str) -> None:
    raise FabricE2EError(message)


class _StubAgentServer(HTTPServer):
    """HTTPServer subclass that records inbound messages and supports an async completion callback."""
    allow_reuse_address = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.received_messages: list[dict] = []
        self.completion_callback = None  # callable(sender_kid, req, task_id, context_id) -> None
        self.providers: list[dict] = []


class _StubAgentHandler(BaseHTTPRequestHandler):
    """Minimal A2A agent stub — acknowledges synchronously, fires async completion callback."""

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b"{}"
        try:
            req = json.loads(body)
        except Exception:
            req = {}

        port = self.server.server_address[1]
        # task_id is stable per port so the async completion can reference the same task.
        task_id = f"task-stub-{port}"
        context_id = f"ctx-{uuid4().hex[:8]}"
        is_jsonrpc = bool(req.get("jsonrpc"))

        if is_jsonrpc:
            rpc_id = req.get("id", "stub-id")
            agent_name = next(
                (p["name"] for p in self.server.providers if urlparse(p["a2a_url"]).port == port),
                f"agent-{port}",
            )
            # Spec-compliant SendMessageResponse: oneof satisfied with `task` only.
            # context_id is REQUIRED on all server-originated messages (A2A spec §Message).
            # Threading uses taskId/contextId, not a custom metadata.inReplyTo.
            payload = json.dumps({
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "task": {
                        "id": task_id,
                        "contextId": context_id,
                        "status": {
                            "state": "TASK_STATE_SUBMITTED",
                            "message": {
                                "role": "ROLE_AGENT",
                                "messageId": f"ack-{uuid4().hex[:8]}",
                                "contextId": context_id,
                                "taskId": task_id,
                                "parts": [{"text": f"Task acknowledged by {agent_name}"}],
                            },
                        },
                    }
                },
            }).encode("utf-8")
        else:
            # Non-JSON-RPC callback receipt — minimal acknowledgement, no envelope.
            payload = b"{}"

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

        sender_kid = self.headers.get("X-Agent-Id", "")
        self.server.received_messages.append({"sender_kid": sender_kid, "request": req})

        # Only fire the async callback for JSON-RPC A2A messages, not plain callbacks.
        if is_jsonrpc and self.server.completion_callback and sender_kid:
            threading.Thread(
                target=self.server.completion_callback,
                args=(sender_kid, dict(req), task_id, context_id),
                daemon=True,
            ).start()

    def log_message(self, fmt, *args):
        print(f"  [stub:{self.server.server_address[1]}] {fmt % args}")


def _start_stub_agents(providers: list[dict]) -> dict[str, _StubAgentServer]:
    servers: dict[str, _StubAgentServer] = {}
    for p in providers:
        port = int(p["a2a_url"].split(":")[-1].split("/")[0])
        srv = _StubAgentServer(("0.0.0.0", port), _StubAgentHandler)
        srv.providers = providers
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers[p["name"]] = srv
        print(f"  Stub agent listening on http://0.0.0.0:{port}")
    return servers


def _stop_stub_agents(servers: dict[str, _StubAgentServer]) -> None:
    for srv in servers.values():
        srv.shutdown()


def _make_completion_callback(
    provider: dict, own_kid: str, gate: threading.Event | None = None
):
    """Return a callable that sends an asynchronous reply through the Fabric.

    The first Fabric-routed request arrives at this stub as JSON-RPC.  After the
    synchronous ack, this callback sends a second JSON-RPC a2a.SendMessage request
    back to the original sender's Fabric route.
    If *gate* is provided the send blocks until gate.set().
    """
    def _send_completion(
        sender_kid: str,
        original_req: dict,
        task_id: str = "",
        context_id: str = "",
    ) -> None:
        if gate is not None:
            print(f"  [stub:{provider['name']}] Reply ready — waiting for gate")
            gate.wait()
            print(f"  [stub:{provider['name']}] Gate released — routing reply")

        completion_payload = {
            "jsonrpc": "2.0",
            "id": f"reply-{uuid4().hex[:8]}",
            "method": "a2a.SendMessage",
            "params": {
                "message": {
                    "messageId": f"done-{uuid4().hex[:8]}",
                    "role": "agent",
                    "contextId": context_id,
                    "taskId": task_id,
                    "parts": [
                        {"text": f"Task assigned to {provider['name']} completed successfully."}
                    ],
                    "extensions": [TASK_T_NL_URI],
                }
            },
        }
        reply_url = _fabric_url(f"a2a/{sender_kid}/message:send")

        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Agent-Id": own_kid,
            "A2A-Extensions": TASK_T_NL_URI,
        }

        data = json.dumps(completion_payload).encode("utf-8")
        ssl_ctx = ssl.create_default_context()
        ssl_ctx.load_cert_chain(certfile=provider["cert"], keyfile=provider["key"])

        for attempt in range(1, 11):
            try:
                req_obj = request.Request(reply_url, data=data, headers=headers, method="POST")
                with request.urlopen(req_obj, timeout=15, context=ssl_ctx) as resp:
                    resp_body = resp.read()
                print(
                    f"  [stub:{provider['name']}] Reply routed to {sender_kid} "
                    f"(attempt {attempt}) → {resp_body.decode('utf-8', errors='replace')[:120]}"
                )
                return
            except error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")
                if exc.code == 502 and "no backing endpoint" in detail and attempt < 10:
                    print(
                        f"  [stub:{provider['name']}] Reply attempt {attempt}/10: "
                        "502 'no backing endpoint' — retry in 1 s"
                    )
                    time.sleep(1)
                    continue
                print(
                    f"  [stub:{provider['name']}] Reply to {sender_kid} FAILED "
                    f"HTTP {exc.code}: {detail[:120]}"
                )
                return
            except Exception as exc:
                print(f"  [stub:{provider['name']}] Reply to {sender_kid} FAILED: {exc!r}")
                return

    return _send_completion


def _fabric_url(path: str) -> str:
    return f"{FABRIC_API_BASE_URL.rstrip('/')}/{path.lstrip('/')}"


def _ssl_context_for_provider(provider: dict) -> ssl.SSLContext:
    cert_path = Path(provider["cert"])
    key_path = Path(provider["key"])
    if not cert_path.exists():
        _fail(f"Provider cert not found: {cert_path}")
    if not key_path.exists():
        _fail(f"Provider key not found: {key_path}")
    context = ssl.create_default_context()
    context.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
    return context


def _b64der(cert) -> str:
    """Standard base64 DER encoding of a certificate (RFC 7515 §4.1.6 x5c)."""
    return base64.b64encode(cert.public_bytes(Encoding.DER)).decode("ascii")


def _b64url(data: bytes) -> str:
    """URL-safe base64 without padding."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _snake_to_camel(key: str) -> str:
    parts = key.split("_")
    return parts[0] + "".join(p.capitalize() for p in parts[1:])


def _camelify_card(obj):
    """Recursively convert snake_case dict keys to camelCase, dropping None values.

    Mirrors AgentCard.model_dump(by_alias=True, exclude_none=True) so that the
    JWS signing payload matches what the server reconstructs during verification
    (canonical_card_payload in ca/signing.py).
    """
    if isinstance(obj, dict):
        return {
            _snake_to_camel(k): _camelify_card(v)
            for k, v in obj.items()
            if v is not None
        }
    if isinstance(obj, list):
        return [_camelify_card(i) for i in obj]
    return obj


def _provider_signature(agent_card_dict: dict, provider: dict) -> dict:
    """Build a JWS flattened-JSON signature over the canonical agent card payload.

    Matches the server-side canonical_card_payload() in ca/signing.py:
    model_dump(by_alias=True, exclude_none=True), pop signatures,
    json.dumps(sort_keys=True).
    """
    with open(provider["key"], "rb") as fh:
        private_key = serialization.load_pem_private_key(fh.read(), password=None)
    with open(provider["cert"], "rb") as fh:
        leaf_cert = x509.load_pem_x509_certificate(fh.read())
    with open(INTERMEDIATE_CERT_PATH, "rb") as fh:
        intermediate_cert = x509.load_pem_x509_certificate(fh.read())

    payload_dict = _camelify_card({k: v for k, v in agent_card_dict.items() if k != "signatures"})
    payload_bytes = json.dumps(payload_dict, sort_keys=True, separators=(",", ":")).encode("utf-8")

    protected_dict = {
        "alg": "RS256",
        "kid": provider["organization"],
        "x5c": [_b64der(leaf_cert), _b64der(intermediate_cert)],
    }
    protected_b64 = _b64url(
        json.dumps(protected_dict, sort_keys=True, separators=(",", ":")).encode("utf-8")
    )
    payload_b64 = _b64url(payload_bytes)

    signing_input = f"{protected_b64}.{payload_b64}".encode("ascii")
    sig_bytes = private_key.sign(signing_input, asym_padding.PKCS1v15(), hashes.SHA256())

    return {"protected": protected_b64, "signature": _b64url(sig_bytes)}


def _request_json(
    method: str,
    path: str,
    payload: dict | None = None,
    context: ssl.SSLContext | None = None,
    extra_headers: dict | None = None,
    tolerate_http: set[int] | None = None,
) -> dict:
    headers = {"Accept": "application/json"}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if path == "agents":
        headers["A2A-Extensions"] = FABRIC_REGISTRY_URI
    if extra_headers:
        headers.update(extra_headers)

    req = request.Request(_fabric_url(path), data=data, headers=headers, method=method)
    try:
        with request.urlopen(req, timeout=15, context=context) as resp:
            body = resp.read()
    except error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")
        if tolerate_http and exc.code in tolerate_http:
            return {"_http_status": exc.code, "_detail": details}
        _fail(f"{method} {path} failed with HTTP {exc.code}: {details}")
    except error.URLError as exc:
        _fail(f"{method} {path} failed: {exc.reason}")

    if not body:
        return {}
    return json.loads(body.decode("utf-8"))


def _pause(message: str) -> None:
    """Pause the script and wait for user confirmation."""
    try:
        reply = input(f"\n[PAUSE] {message} — press Enter to continue, or type 'abort' to stop: ")
    except (EOFError, OSError):
        _fail(
            f"Interactive pause requested but stdin is not available. "
            f"Run the script from an interactive terminal. Pause message: {message}"
        )
    if reply.strip().lower() == "abort":
        _fail(f"Test aborted by user at pause: {message}")


def _delete_agent(agent_id: str, context: ssl.SSLContext | None = None) -> None:
    req = request.Request(_fabric_url(f"agents/{agent_id}"), method="DELETE")
    try:
        request.urlopen(req, timeout=15, context=context).close()
    except error.HTTPError as exc:
        if exc.code != 404:
            raise
    except error.URLError:
        pass


def _list_registered_boyle_ports(context: ssl.SSLContext) -> set[int]:
    """Return the set of ports already registered under _AGENT_HOST in the Fabric."""
    prefix = f"{_AGENT_HOST}:"
    try:
        response = _request_json("GET", "agents", context=context)
    except FabricE2EError:
        return set()
    if not isinstance(response, list):
        return set()

    ports: set[int] = set()
    for agent in response:
        agent_card = agent.get("agent_card") or {}
        for iface in (agent_card.get("supported_interfaces") or agent_card.get("supportedInterfaces") or []):
            url = iface.get("url", "")
            if url.startswith(prefix):
                port_str = url[len(prefix):].split("/")[0]
                try:
                    ports.add(int(port_str))
                except ValueError:
                    pass
        fabric_profile = agent.get("fabric_profile") or {}
        url = (fabric_profile.get("deployment") or {}).get("url", "")
        if url.startswith(prefix):
            port_str = url[len(prefix):].split("/")[0]
            try:
                ports.add(int(port_str))
            except ValueError:
                pass
    return ports


def _pick_agent_ports(context: ssl.SSLContext, count: int) -> list[int]:
    """Return *count* ports in [_PORT_MIN, _PORT_MAX] unlikely to collide with running tests.

    Finds the first free port in the range, applies a random jitter of
    1.._PORT_JITTER_MAX to reduce collision probability for concurrent runs, then
    walks forward to collect *count* ports that are actually free in the registry.
    """
    used = _list_registered_boyle_ports(context)
    print(f"  -> Ports in use under {_AGENT_HOST}: {sorted(used) or 'none'}")

    first_free = next(
        (p for p in range(_PORT_MIN, _PORT_MAX + 1) if p not in used),
        _PORT_MIN,
    )
    jitter = random.randint(1, _PORT_JITTER_MAX)
    start = min(first_free + jitter, _PORT_MAX - count + 1)

    ports: list[int] = []
    for p in range(start, _PORT_MAX + 1):
        if p not in used:
            ports.append(p)
            if len(ports) == count:
                break

    print(f"  -> Selected ports {ports} (first_free={first_free}, jitter=+{jitter})")
    return ports


def run_full_scenario() -> None:
    """Register 3 agents on the shared Fabric, discover, communicate with A2A-T."""
    ssl_contexts = [_ssl_context_for_provider(p) for p in _PROVIDERS]
    wireless_ctx = ssl_contexts[0]
    run_id = uuid4().hex[:8]
    agents: dict[str, dict] = {}

    # Pre-flight runs before port selection so stale registrations don't inflate
    # the used-port set and we start with a clean registry view.
    agent_names = [p["name"] for p in _PROVIDERS]
    _e2e_name_prefixes = tuple(f"{n} E2E" for n in agent_names)
    print("\n=== Pre-flight: scanning for stale E2E agents ===")
    try:
        _listed = _request_json("GET", "agents", context=wireless_ctx)
        for _entry in (_listed if isinstance(_listed, list) else []):
            _card_name = (_entry.get("agent_card") or {}).get("name", "")
            if _card_name.startswith(_e2e_name_prefixes):
                _stale_key = _entry.get("kid") or _entry.get("agent_id", "")
                if _stale_key:
                    print(f"  Removing stale agent {_card_name!r} ({_stale_key})")
                    _delete_agent(_stale_key, context=wireless_ctx)
    except Exception as _exc:
        print(f"  Pre-flight warning: {_exc!r}")

    print(f"\n=== Step 0: Selecting agent URLs (run_id={run_id}) ===")
    ports = _pick_agent_ports(wireless_ctx, count=len(_PROVIDERS))
    _runtime_providers = [
        {**p, "a2a_url": f"{_AGENT_HOST}:{port}"}
        for p, port in zip(_PROVIDERS, ports)
    ]
    for rp in _runtime_providers:
        print(f"  {rp['name']}: {rp['a2a_url']}")

    print("\n=== Pre-test: starting stub agent servers ===")
    stub_servers = _start_stub_agents(_runtime_providers)

    _interrupted = False
    try:
        # Step 1: Register 3 domain agents, one per provider with its own mTLS context
        print(f"\n=== Step 1: Registering 3 domain agents (run_id={run_id}) ===")
        for provider, ctx in zip(_runtime_providers, ssl_contexts):
            agent_name = f"{provider['name']} E2E {run_id}"
            print(
                f"  -> POST /agents  name={agent_name!r}  "
                f"org={provider['organization']}  url={provider['a2a_url']}"
            )
            # All REQUIRED AgentCard fields populated per the A2A spec:
            #   name, description, version, provider (url + organization),
            #   supportedInterfaces, capabilities, defaultInputModes,
            #   defaultOutputModes, skills.
            # protocolBinding is "JSONRPC" to match the live gateway backing-endpoint
            # creation path for these externally hosted test stubs.
            agent_card: dict = {
                "name": agent_name,
                "description": (
                    f"{provider['name']} registered by cross-domain fault-management E2E test"
                ),
                "version": "1.0.0",
                "provider": {
                    "organization": provider["organization"],
                    "url": (
                        "https://example.org/"
                        + provider["organization"].lower().replace(" ", "-").replace("_", "-")
                    ),
                },
                "skills": [
                    {
                        "id": provider["scenario"].lower().replace("functional_scenario_", ""),
                        "name": provider["name"],
                        "description": f"{provider['name']} skill for {provider['scenario']}",
                    }
                ],
                "default_input_modes": ["application/json", "text/plain"],
                "default_output_modes": ["application/json", "text/plain"],
                "capabilities": {
                    "push_notifications": True,
                },
                "supported_interfaces": [
                    {
                        "url": provider["a2a_url"],
                        "protocol_binding": "JSONRPC",
                        "protocol_version": "1.0",
                    }
                ],
            }
            sig = _provider_signature(agent_card, provider)
            agent_card["signatures"] = [sig]

            resp = _request_json(
                "POST",
                "agents",
                {
                    "agent_card": agent_card,
                    "fabric_profile": {
                        "agentKind": "AGENT_KIND_UTILITY_BASED",
                        "functionalScenario": provider["scenario"],
                        "deployment": {
                            "domain": provider["domain"],
                            "layer": "NETWORK_LAYER_NETWORK",
                            "region": "Dublin",
                            "url": provider["a2a_url"],
                        },
                    },
                },
                context=ctx,
            )
            kid = resp.get("kid", "")
            assert kid, f"kid missing from registration response: {resp}"
            assert re.match(r"^[a-z0-9-]+--[a-z0-9-]+-[a-z0-9]{8}$", kid), (
                f"kid {kid!r} does not match expected pattern <org-slug>--<name-slug>-<8hex>"
            )
            agents[provider["name"]] = {
                "agentId": resp["agent_id"],
                "kid": kid,
                "name": agent_name,
                "ctx": ctx,
            }
            print(f"     registered: agent_id={resp['agent_id']}  kid={kid}")

        assert len(agents) == 3
        print(f"=== Step 1 done: {len(agents)} agents registered ===")

        # Arm Transport stub for an async Fabric-routed reply.
        # The gate lets the main thread pause before releasing the reply.
        completion_gate = threading.Event()
        stub_servers["Transport Agent"].completion_callback = _make_completion_callback(
            _runtime_providers[1], agents["Transport Agent"]["kid"], gate=completion_gate
        )
        print(
            f"  Transport stub armed for async Fabric-routed reply "
            f"(kid={agents['Transport Agent']['kid']})"
        )

        _pause(f"Registered {len(agents)} agents (run_id={run_id}). Inspect the registry, then continue.")

        # Step 2: Wireless agent discovers transport agent via Fabric
        print("\n=== Step 2: Discovering Transport agent via /agents:search ===")
        search_filter = {
            "domain": "NETWORK_DOMAIN_TRANSPORT",
            "functionalScenario": "FUNCTIONAL_SCENARIO_SERVICE_PROVISIONING",
        }
        print(f"  filter: {json.dumps(search_filter)}")
        discovered = _request_json("POST", "agents:search", search_filter, context=wireless_ctx)
        print(f"  hits: {len(discovered) if isinstance(discovered, list) else 'n/a'}")
        print(f"  response: {json.dumps(discovered, indent=2)}")
        transport = agents["Transport Agent"]
        assert any(
            agent.get("agent_id") == transport["agentId"]
            or agent.get("kid") == transport["kid"]
            or agent.get("agent_card", {}).get("name") == transport["name"]
            for agent in discovered
        )
        print(f"  matched Transport agent: kid={transport['kid']}  name={transport['name']!r}")

        # Step 3: Wireless agent sends Task-T fault diagnosis to Transport agent
        print("\n=== Step 3: Building Task-T fault-management message ===")
        task = TelecomTask(
            task_description="Check transport link DUB-TRN-042 for fault correlation",
            target_type=TelecomTaskType.FAULT_MANAGEMENT,
            constraints=TaskConstraints(priority=TaskPriority.HIGH),
        )
        print("  TelecomTask object:")
        print(f"    task_description = {task.task_description!r}")
        print(f"    target_type      = {task.target_type}")
        print(f"    constraints      = priority={task.constraints.priority}")

        serialized = serialize_telecom_task(task)
        print("  Serialized Task-T payload (serialize_telecom_task):")
        print(json.dumps(serialized, indent=2))

        part = {"text": task.task_description}
        set_extension_metadata(part, TASK_T_NL_URI, serialized)
        print(f"  Extension URI: {TASK_T_NL_URI}")
        print("  Message part with Task-T extension metadata attached:")
        print(json.dumps(part, indent=2))

        task_data = parse_extension_metadata(part, TASK_T_NL_URI)
        print("  Round-tripped Task-T payload (parse_extension_metadata):")
        print(json.dumps(task_data, indent=2))
        assert task_data["targetType"] == "TELECOM_TASK_TYPE_FAULT_MANAGEMENT"
        assert task_data["constraints"]["priority"] == "TASK_PRIORITY_HIGH"
        print("  Assertions passed: targetType=FAULT_MANAGEMENT, priority=HIGH")

        transport_agent_id = transport["agentId"]
        a2a_message = {
            "messageId": f"msg-task-{run_id}",
            "role": "user",
            "parts": [part],
            "extensions": [TASK_T_NL_URI],
        }
        jsonrpc_id = f"req-task-{run_id}"

        def _extract_task_id(resp: dict) -> str | None:
            # SendMessageResponse oneof: spec-compliant stub returns task only.
            payload = resp.get("result") if isinstance(resp.get("result"), dict) else resp
            return (payload.get("task") or {}).get("id")

        transport_kid = transport["kid"]
        wireless_kid = agents["Wireless Agent"]["kid"]

        send_payload = {
            "jsonrpc": "2.0",
            "id": jsonrpc_id,
            "method": "a2a.SendMessage",
            "params": {
                "message": a2a_message,
            },
        }
        send_headers = {
            "A2A-Extensions": TASK_T_NL_URI,
            "X-Agent-Id": wireless_kid,
        }
        print(f"  -> POST /a2a/{transport_kid}/message:send  (JSON-RPC)")
        print(f"     X-Agent-Id: {wireless_kid}")
        print(f"     async reply route: /a2a/{wireless_kid}/message:send")

        # Poll for up to ~10s while the agentgateway propagates routing config.
        send_resp: dict = {}
        for attempt in range(1, 11):
            send_resp = _request_json(
                "POST",
                f"a2a/{transport_kid}/message:send",
                send_payload,
                context=wireless_ctx,
                extra_headers=send_headers,
                tolerate_http={502},
            )
            if "_http_status" not in send_resp:
                print(f"  Fabric routed send succeeded on attempt {attempt}/10")
                break
            detail = send_resp.get("_detail", "")
            if "no backing endpoint" in detail:
                if attempt < 10:
                    print(
                        f"  attempt {attempt}/10: 502 'no backing endpoint' — "
                        "gateway propagating, retry in 1s"
                    )
                    time.sleep(1)
                    continue
                _fail(
                    f"Fabric routed send to {transport_kid} still returned 502 "
                    f"'no backing endpoint' after 10 attempts — stub is running "
                    f"on {_runtime_providers[1]['a2a_url']} so this is unexpected: {detail}"
                )
            _fail(
                f"Fabric routed send to {transport_kid} failed with "
                f"HTTP {send_resp['_http_status']} after {attempt} attempt(s): {detail}"
            )

        print(f"  Fabric response: {json.dumps(send_resp, indent=2)}")
        fab_task_id: str | None = None
        if "_http_status" in send_resp:
            print(
                f"  Note: Agent Fabric returned {send_resp['_http_status']} — "
                "agent backing endpoint not reachable in this environment"
            )
            send_result = f"Fabric HTTP {send_resp['_http_status']}"
        else:
            fab_task_id = _extract_task_id(send_resp)
            assert fab_task_id, f"Expected task ID in Fabric send response, got: {send_resp}"
            send_result = f"Fabric id={fab_task_id}"
            print(f"  Task-T delivered via Fabric to kid={transport_kid}: {send_result}")

            # Verify spec-compliant synchronous ack:
            # SendMessageResponse oneof → task (not task + message simultaneously).
            # Task status TASK_STATE_SUBMITTED with server message using taskId threading.
            ack_task = (send_resp.get("result") or send_resp).get("task", {})
            ack_status = ack_task.get("status", {})
            assert ack_status.get("state") == "TASK_STATE_SUBMITTED", (
                f"Expected TASK_STATE_SUBMITTED, got: {ack_status.get('state')!r}"
            )
            ack_msg = ack_status.get("message", {})
            assert ack_msg.get("role") == "ROLE_AGENT", (
                f"Expected ack role ROLE_AGENT, got: {ack_msg.get('role')!r}"
            )
            ack_parts = ack_msg.get("parts", [])
            assert any(
                "acknowledged" in (p.get("text") or "").lower() for p in ack_parts
            ), f"Ack parts missing expected 'acknowledged' text: {ack_parts}"
            assert ack_msg.get("taskId") == fab_task_id, (
                f"taskId mismatch: expected {fab_task_id!r}, "
                f"got: {ack_msg.get('taskId')!r}"
            )
            print(
                f"  Transport ack: state={ack_status['state']!r}  "
                f"taskId={ack_msg.get('taskId')!r}  "
                f"text={(ack_parts[0].get('text', '') if ack_parts else 'n/a')!r}"
            )

            _pause(
                f"Task-T sent ({send_result}) and sync ack received (TASK_STATE_SUBMITTED). "
                "Inspect the exchanged messages, then press Enter to release the async reply."
            )
            completion_gate.set()

            # Step 4: Wait for Transport stub's asynchronous reply on the Wireless stub.
            print("\n=== Step 4: Waiting for routed async reply from Transport stub ===")
            wireless_stub = stub_servers["Wireless Agent"]
            deadline = time.time() + 20
            reply_msg: dict | None = None
            while time.time() < deadline:
                for recorded in list(wireless_stub.received_messages):
                    req_body = recorded.get("request") or {}
                    message = (req_body.get("params") or {}).get("message") or {}
                    parts = message.get("parts", [])
                    if (
                        recorded.get("sender_kid") == transport_kid
                        and any("completed" in (p.get("text") or "").lower() for p in parts)
                    ):
                        reply_msg = recorded
                        break
                if reply_msg:
                    break
                time.sleep(0.5)

            assert reply_msg, (
                "Wireless stub did not receive an async Fabric-routed reply "
                "from Transport within 20 s"
            )
            reply_body = reply_msg["request"] or {}
            reply_payload = (reply_body.get("params") or {}).get("message") or {}
            reply_parts = reply_payload.get("parts", [])
            if fab_task_id:
                assert reply_payload.get("taskId") == fab_task_id, (
                    f"Reply task ID {reply_payload.get('taskId')!r} "
                    f"doesn't match send task ID {fab_task_id!r}"
                )
            assert any(
                "completed" in (p.get("text") or "").lower() for p in reply_parts
            ), f"Reply parts missing 'completed' text: {reply_parts}"
            print(
                f"  Reply received: sender={reply_msg.get('sender_kid')!r}  "
                f"task_id={reply_payload.get('taskId')!r}  "
                f"text={(reply_parts[0].get('text', '') if reply_parts else 'n/a')!r}"
            )
            print("=== Step 4 done: async reply received on Wireless stub ===")

        # Step 5: Verify agent status queries work (using kid as key)
        print("\n=== Step 5: Checking operational status of registered agents ===")
        for agent in agents.values():
            status = _request_json(
                "GET",
                f"agents/{agent['kid']}/status",
                context=wireless_ctx,
            )
            print(f"  {agent['name']!r} (kid={agent['kid']}) -> {status.get('operational_state')}")
            assert status["operational_state"] == "AGENT_OPERATIONAL_STATE_ACTIVE"
        print("=== Step 5 done: all agents ACTIVE ===")

    except KeyboardInterrupt:
        _interrupted = True
        raise
    finally:
        print("\n=== Stopping stub agent servers ===")
        _stop_stub_agents(stub_servers)
        if agents:
            if not _interrupted:
                _pause(
                    f"About to deregister {len(agents)} agents (run_id={run_id}). "
                    "Confirm to proceed with cleanup."
                )
            print(f"\n=== Cleanup: deleting {len(agents)} agents ===")
            for agent in agents.values():
                print(f"  DELETE /agents/{agent['kid']}  ({agent['name']!r})")
                try:
                    _delete_agent(agent["kid"], context=agent.get("ctx", wireless_ctx))
                except Exception as exc:
                    print(f"  Warning: {agent['name']!r} deregistration failed: {exc}", file=sys.stderr)


def main() -> int:
    if not _LIVE_INFRA_AVAILABLE:
        print(
            "SKIP: Live Fabric E2E provider certs not found; run this script on boyle-rc.",
            file=sys.stderr,
        )
        return 0

    if not sys.stdin.isatty():
        print(
            "FAIL: Live Fabric E2E requires an interactive terminal for inspection pauses.",
            file=sys.stderr,
        )
        return 1

    try:
        run_full_scenario()
    except FabricE2EError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    except AssertionError as exc:
        detail = f": {exc}" if str(exc) else ""
        print(f"FAIL: assertion failed{detail}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130

    print("\nPASS: Fabric E2E scenario completed successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
