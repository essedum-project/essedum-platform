"""Standalone Fabric echo test: register a Wireless agent and message CRM Agent."""

import base64
import json
import random
import re
import ssl
import sys
from pathlib import Path
from urllib import error, request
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
from a2a_telecom.extension import TASK_T_NL_URI, set_extension_metadata

FABRIC_API_BASE_URL = "https://agent-fabric-api.boyle-rc.org/"
FABRIC_REGISTRY_URI = "https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1"
INTERMEDIATE_CERT_PATH = "/opt/ca/intermediate/certs/intermediate.cert.pem"
CRM_AGENT_NAME = "CRM Agent"

_AGENT_HOST = "http://agent.boyle-rc.org"
_PORT_MIN = 50001
_PORT_MAX = 59999
_PORT_JITTER_MAX = 100

WIRELESS_PROVIDER = {
    "name": "Wireless Agent",
    "domain": "NETWORK_DOMAIN_RAN",
    "scenario": "FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT",
    "organization": "Test-Provider-1",
    "cert": "/opt/ca/intermediate/certs/Test-Provider-1.cert.pem",
    "key": "/opt/ca/intermediate/private/Test-Provider-1.key.pem",
}

_LIVE_INFRA_AVAILABLE = Path(INTERMEDIATE_CERT_PATH).exists() and all(
    Path(WIRELESS_PROVIDER[p]).exists() for p in ("cert", "key")
)


class FabricEchoError(RuntimeError):
    """Raised when the standalone Fabric echo test fails."""


def _fail(message: str) -> None:
    raise FabricEchoError(message)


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
    """Build a detached JWS flattened-JSON signature for the AgentCard."""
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
) -> dict | list:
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
        with request.urlopen(req, timeout=30, context=context) as resp:
            body = resp.read()
    except error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")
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
        request.urlopen(req, timeout=30, context=context).close()
    except error.HTTPError as exc:
        if exc.code != 404:
            details = exc.read().decode("utf-8", errors="replace")
            _fail(f"DELETE agents/{agent_id} failed with HTTP {exc.code}: {details}")
    except error.URLError as exc:
        _fail(f"DELETE agents/{agent_id} failed: {exc.reason}")


def _list_registered_boyle_ports(context: ssl.SSLContext) -> set[int]:
    """Return the set of ports already registered under _AGENT_HOST in the Fabric."""
    prefix = f"{_AGENT_HOST}:"
    try:
        response = _request_json("POST", "agents:search", {}, context=context)
    except FabricEchoError:
        return set()
    if not isinstance(response, list):
        return set()

    ports: set[int] = set()
    for agent in response:
        # URLs appear in agent_card.supportedInterfaces and fabric_profile.deployment
        agent_card = agent.get("agent_card") or {}
        for iface in (agent_card.get("supported_interfaces") or []):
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


def _pick_agent_port(context: ssl.SSLContext) -> int:
    """Return a port in [_PORT_MIN, _PORT_MAX] unlikely to collide with running tests.

    Finds the first free port in the range, then adds a random jitter of
    1.._PORT_JITTER_MAX to reduce the chance of two concurrent registrations
    picking the same port when they both observe the same 'first free' slot.
    """
    used = _list_registered_boyle_ports(context)
    print(f"  -> Ports in use under {_AGENT_HOST}: {sorted(used) or 'none'}")

    first_free = next(
        (p for p in range(_PORT_MIN, _PORT_MAX + 1) if p not in used),
        _PORT_MIN,
    )
    jitter = random.randint(1, _PORT_JITTER_MAX)
    port = min(first_free + jitter, _PORT_MAX)
    print(f"  -> Selected port {port} (first_free={first_free}, jitter=+{jitter})")
    return port


def _register_wireless_agent(context: ssl.SSLContext, run_id: str, a2a_url: str) -> dict:
    provider = WIRELESS_PROVIDER
    agent_name = f"{provider['name']} Echo {run_id}"
    agent_card = {
        "name": agent_name,
        "description": f"{provider['name']} registered by Fabric echo test run {run_id}",
        "version": "1.0.0",
        "provider": {
            "organization": provider["organization"],
            "url": "https://example.org/test-provider-1",
        },
        "skills": [
            {
                "id": "fault-management",
                "name": "Fault Management",
                "description": "RAN domain fault detection, diagnosis, and resolution",
            }
        ],
        "default_input_modes": ["application/json", "text/plain"],
        "default_output_modes": ["application/json", "text/plain"],
        "capabilities": {
            "push_notifications": False,
        },
        "supported_interfaces": [
            {
                "url": a2a_url,
                "protocol_binding": "JSONRPC",
                "protocol_version": "1.0",
            }
        ],
    }
    agent_card["signatures"] = [_provider_signature(agent_card, provider)]

    response = _request_json(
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
                    "url": a2a_url,
                },
            },
        },
        context=context,
    )
    if not isinstance(response, dict):
        _fail(f"Unexpected registration response: {response}")

    kid = response.get("kid", "")
    if not kid:
        _fail(f"kid missing from registration response: {response}")
    if not re.match(r"^[a-z0-9-]+--[a-z0-9-]+-[a-z0-9]{8}$", kid):
        _fail(f"kid {kid!r} does not match expected pattern <org-slug>--<name-slug>-<8hex>")

    return {
        "agent_id": response.get("agent_id", ""),
        "kid": kid,
        "name": agent_name,
        "registration_response": response,
    }


def _search_crm_agent(context: ssl.SSLContext) -> tuple[list[dict], dict]:
    search_attempts = [
        {"query": CRM_AGENT_NAME},
    ]

    last_results: list[dict] = []
    for search_filter in search_attempts:
        print(f"  -> POST /agents:search {json.dumps(search_filter)}")
        response = _request_json("POST", "agents:search", search_filter, context=context)
        if not isinstance(response, list):
            _fail(f"Unexpected search response for {search_filter}: {response}")

        last_results = response
        exact_matches = [
            agent
            for agent in response
            if (agent.get("agent_card") or {}).get("name") == CRM_AGENT_NAME
        ]
        if exact_matches:
            return response, exact_matches[0]

    _fail(
        f"No agent named {CRM_AGENT_NAME!r} found. "
        f"Last search response: {json.dumps(last_results, indent=2)}"
    )


def _send_echo_message(
    context: ssl.SSLContext,
    sender_id: str,
    crm_agent: dict,
    run_id: str,
) -> dict | list:
    crm_kid = crm_agent.get("kid") or crm_agent.get("agent_id")
    if not crm_kid:
        _fail(f"CRM search result does not include kid or agent_id: {crm_agent}")

    task = TelecomTask(
        task_description=f"Echo fault-management request from Wireless Agent run {run_id}",
        target_type=TelecomTaskType.FAULT_MANAGEMENT,
        constraints=TaskConstraints(priority=TaskPriority.HIGH),
    )
    print("  TelecomTask object:")
    print(f"    task_description = {task.task_description!r}")
    print(f"    target_type      = {task.target_type}")
    print(f"    constraints      = priority={task.constraints.priority}")

    serialized = serialize_telecom_task(task)
    print("  Serialized Task-T payload:")
    print(json.dumps(serialized, indent=2))

    part: dict = {"text": task.task_description}
    set_extension_metadata(part, TASK_T_NL_URI, serialized)

    message = {
        "messageId": f"msg-echo-{run_id}",
        "role": "user",
        "parts": [part],
        "extensions": [TASK_T_NL_URI],
    }
    payload = {"message": message}
    headers = {
        "X-Agent-Id": sender_id,
        "A2A-Extensions": TASK_T_NL_URI,
    }

    print(f"  -> POST /a2a/{crm_kid}/message:send")
    print(f"     X-Agent-Id: {sender_id}")
    print(f"     A2A-Extensions: {TASK_T_NL_URI}")
    print(f"     task_description: {task.task_description!r}")
    print("Request payload:")
    print(json.dumps(payload, indent=2))

    return _request_json(
        "POST",
        f"a2a/{crm_kid}/message:send",
        payload,
        context=context,
        extra_headers=headers,
    )


def run_echo_scenario() -> None:
    context = _ssl_context_for_provider(WIRELESS_PROVIDER)
    run_id = uuid4().hex[:8]
    wireless_agent: dict | None = None

    try:
        print(f"\n=== Step 0: Selecting agent URL (run_id={run_id}) ===")
        port = _pick_agent_port(context)
        a2a_url = f"{_AGENT_HOST}:{port}"
        print(f"  -> Agent URL: {a2a_url}")

        print(f"\n=== Step 1: Registering Wireless agent (run_id={run_id}) ===")
        wireless_agent = _register_wireless_agent(context, run_id, a2a_url)
        print("Registration response:")
        print(json.dumps(wireless_agent["registration_response"], indent=2))
        print(f"Registered Wireless agent kid={wireless_agent['kid']} name={wireless_agent['name']!r}")

        _pause("Inspect the registered Wireless agent in the Fabric, then continue.")

        print(f"\n=== Step 2: Searching for {CRM_AGENT_NAME!r} ===")
        search_results, crm_agent = _search_crm_agent(context)
        print("Search response:")
        print(json.dumps(search_results, indent=2))
        print(
            "Selected CRM agent: "
            f"kid={crm_agent.get('kid') or crm_agent.get('agent_id')} "
            f"name={(crm_agent.get('agent_card') or {}).get('name')!r}"
        )

        _pause("Inspect the CRM Agent search results, then continue.")

        print(f"\n=== Step 3: Sending echo message to {CRM_AGENT_NAME!r} through Fabric ===")
        response = _send_echo_message(context, wireless_agent["agent_id"], crm_agent, run_id)
        print("CRM Agent response:")
        print(json.dumps(response, indent=2))

        _pause("Inspect the CRM Agent response, then continue to deregister the Wireless agent.")

        print("\n=== Step 4: Deregistering Wireless agent ===")
        print(f"  DELETE /agents/{wireless_agent['kid']}  ({wireless_agent['name']!r})")
        _delete_agent(wireless_agent["kid"], context=context)
        print("Wireless agent deregistered.")
        wireless_agent = None  # already cleaned up; skip the finally block
    finally:
        if wireless_agent is not None:
            print(
                f"\nCleaning up: deregistering {wireless_agent['name']!r} "
                f"({wireless_agent['kid']})...",
                file=sys.stderr,
            )
            try:
                _delete_agent(wireless_agent["kid"], context=context)
                print("  Deregistered.", file=sys.stderr)
            except Exception as exc:
                print(f"  Warning: deregistration failed: {exc}", file=sys.stderr)


def main() -> int:
    if not _LIVE_INFRA_AVAILABLE:
        print(
            "SKIP: Live Fabric echo provider certs not found; run this script on boyle-rc.",
            file=sys.stderr,
        )
        return 0

    if not sys.stdin.isatty():
        print(
            "FAIL: Live Fabric echo test requires an interactive terminal for inspection pauses.",
            file=sys.stderr,
        )
        return 1

    try:
        run_echo_scenario()
    except FabricEchoError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    except AssertionError as exc:
        detail = f": {exc}" if str(exc) else ""
        print(f"FAIL: assertion failed{detail}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130

    print("\nPASS: Fabric echo scenario completed successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
