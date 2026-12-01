"""End-to-end scenario test: Cross-domain fault management with Fabric + A2A-T (#69)."""

import json
import os
import re
import socketserver
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib import error, request
from urllib.parse import urlparse
from uuid import uuid4

import pytest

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
CLIENT_CERT_BUNDLE = os.environ.get("A2AT_CLIENT_CERT_BUNDLE")
AGENT_BASE_URL = os.environ.get("A2AT_AGENT_BASE_URL")  # e.g. "http://185.190.207.212:19100"


def _fabric_url(path: str) -> str:
    return f"{FABRIC_API_BASE_URL.rstrip('/')}/{path.lstrip('/')}"


def _ssl_context() -> ssl.SSLContext:
    if CLIENT_CERT_BUNDLE is None:
        pytest.fail(
            "mTLS client certificate bundle is required. "
            "Set A2AT_CLIENT_CERT_BUNDLE to the PEM bundle path before running this live API test."
        )

    bundle_path = Path(CLIENT_CERT_BUNDLE)
    if not bundle_path.exists():
        pytest.fail(
            f"mTLS client certificate bundle not found: {bundle_path}. "
            "Set A2AT_CLIENT_CERT_BUNDLE to a readable PEM bundle path."
        )

    context = ssl.create_default_context()
    context.load_cert_chain(certfile=bundle_path)
    return context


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
        pytest.fail(f"{method} {path} failed with HTTP {exc.code}: {details}")
    except error.URLError as exc:
        pytest.fail(f"{method} {path} failed: {exc.reason}")

    if not body:
        return {}
    return json.loads(body.decode("utf-8"))


def _pause(message: str) -> None:
    """Pause the test and wait for user confirmation. Requires pytest -s (no capture)."""
    try:
        reply = input(f"\n[PAUSE] {message} — press Enter to continue, or type 'abort' to stop: ")
    except (EOFError, OSError):
        pytest.fail(
            f"Interactive pause requested but stdin is not available. "
            f"Run pytest with -s to disable output capture. Pause message: {message}"
        )
    if reply.strip().lower() == "abort":
        pytest.fail(f"Test aborted by user at pause: {message}")


def _delete_agent(agent_id: str, context: ssl.SSLContext | None = None) -> None:
    req = request.Request(_fabric_url(f"agents/{agent_id}"), method="DELETE")
    try:
        request.urlopen(req, timeout=15, context=context).close()
    except error.HTTPError as exc:
        if exc.code != 404:
            raise
    except error.URLError:
        pass


class _StubAgentHandler(BaseHTTPRequestHandler):
    """Minimal A2A agent stub: accepts any POST, returns a task acknowledgement."""

    agent_label = "agent"

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length)

        def emit(line: str) -> None:
            print(f"  [STUB:{self.agent_label}] {line}")

        emit(f"POST {self.path}  ({length} bytes)")
        a2a_ext = self.headers.get("A2A-Extensions")
        if a2a_ext:
            emit(f"A2A-Extensions: {a2a_ext}")

        # Auto-detect JSON-RPC vs REST: JSON-RPC has the message under params,
        # REST has it at the top level. The stub mirrors the request shape so
        # the test works whether or not the agentgateway sees a JSON-RPC envelope.
        jrpc_id = None
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict) and parsed.get("jsonrpc") == "2.0" and "id" in parsed:
                jrpc_id = parsed["id"]
                emit(f"JSON-RPC method={parsed.get('method')!r}  id={jrpc_id!r}")
                msg = (parsed.get("params") or {}).get("message") or {}
            else:
                emit("REST envelope (no jsonrpc field)")
                msg = (parsed or {}).get("message", {}) if isinstance(parsed, dict) else {}

            emit(
                f"message  id={msg.get('messageId')!r}  role={msg.get('role')!r}  "
                f"extensions={msg.get('extensions') or []}"
            )
            for i, part in enumerate(msg.get("parts") or []):
                if "text" in part:
                    emit(f"  part[{i}].text = {part['text']!r}")
                if "data" in part:
                    emit(f"  part[{i}].data = {json.dumps(part['data'])}")
                if "file" in part:
                    emit(f"  part[{i}].file = {json.dumps(part['file'])}")
                for key, val in (part.get("metadata") or {}).items():
                    emit(f"  part[{i}].metadata[{key}] = {json.dumps(val)}")
        except Exception as exc:
            emit(f"failed to parse body: {exc!r}")
            emit(f"raw body: {body[:500].decode('utf-8', errors='replace')}")

        task = {"id": f"task-stub-{uuid4().hex[:8]}",
                "status": {"state": "TASK_STATE_SUBMITTED"}}
        if jrpc_id is not None:
            resp = json.dumps({"jsonrpc": "2.0", "id": jrpc_id, "result": {"task": task}}).encode("utf-8")
        else:
            resp = json.dumps({"task": task}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)

    def log_message(self, *_):
        pass  # suppress default access-log noise


def _start_stub_server(label: str, port: int) -> socketserver.TCPServer:
    class _LabeledHandler(_StubAgentHandler):
        agent_label = label

    server = socketserver.TCPServer(("", port), _LabeledHandler)
    server.allow_reuse_address = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _parse_agent_base_urls(raw: str | None) -> list[str | None]:
    """Parse A2AT_AGENT_BASE_URL into a per-agent list of length 3.

    Positional mapping: index 0 = Wireless, 1 = Transport, 2 = Core.
    - Empty / unset  → [None, None, None]   (metadata-only mode).
    - Single entry   → broadcast to all three slots (backwards compat).
    - 2-3 entries    → positional; trailing slots stay None.
    - >3 entries     → fail-fast.
    Each entry must include an explicit port.
    """
    if not raw:
        return [None, None, None]
    entries = [u.strip().rstrip("/") for u in raw.split(",")]
    entries = [u for u in entries if u]
    if not entries:
        return [None, None, None]
    if len(entries) > 3:
        pytest.fail(
            f"A2AT_AGENT_BASE_URL accepts at most 3 comma-separated URLs "
            f"(Wireless, Transport, Core); got {len(entries)}: {entries}"
        )
    for url in entries:
        if not urlparse(url).port:
            pytest.fail(
                f"A2AT_AGENT_BASE_URL entry must include an explicit port: {url!r}. "
                "Example: http://185.190.207.212:19100"
            )
    if len(entries) == 1:
        return [entries[0], entries[0], entries[0]]
    return entries + [None] * (3 - len(entries))


class TestCrossDomainFaultManagement:
    def test_full_scenario(self):
        """Register 3 agents on the shared Fabric, discover, communicate with A2A-T."""
        context = _ssl_context()
        run_id = uuid4().hex[:8]
        agents = {}
        stub_servers: list[socketserver.TCPServer] = []

        agent_names = ["Wireless Agent", "Transport Agent", "Core Agent"]
        agent_urls = _parse_agent_base_urls(AGENT_BASE_URL)
        agent_a2a_urls = [f"{u}/a2a" if u else None for u in agent_urls]
        stubs_active = any(agent_urls)

        # Spawn one stub per unique port — three agents sharing a single URL
        # (single-value backwards-compat mode) bind one socket, not three.
        if stubs_active:
            port_to_labels: dict[int, list[str]] = {}
            for name, url in zip(agent_names, agent_urls):
                if url is None:
                    continue
                port = urlparse(url).port
                port_to_labels.setdefault(port, []).append(name)
            for port, labels in port_to_labels.items():
                label = ",".join(labels)
                stub_servers.append(_start_stub_server(label, port))
                print(f"\n  Stub agent server started on port {port}  agents=[{label}]")

        try:
            # Step 1: Register 3 domain agents
            print(f"\n=== Step 1: Registering 3 domain agents (run_id={run_id}) ===")
            for i, (name, domain, scenario, organization) in enumerate([
                ("Wireless Agent", "NETWORK_DOMAIN_RAN", "FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT", "Huawei"),
                ("Transport Agent", "NETWORK_DOMAIN_TRANSPORT", "FUNCTIONAL_SCENARIO_SERVICE_PROVISIONING", "Infosys"),
                ("Core Agent", "NETWORK_DOMAIN_CORE", "FUNCTIONAL_SCENARIO_SERVICE_ASSURANCE", "Infovista"),
            ]):
                this_a2a_url = agent_a2a_urls[i]
                agent_name = f"{name} E2E"
                print(f"  -> POST /agents  name={agent_name!r}  domain={domain}  scenario={scenario}  org={organization}  url={this_a2a_url}")
                agent_card: dict = {
                    "name": agent_name,
                    "description": f"{name} registered by cross-domain fault-management E2E test",
                    "version": "1.0.0",
                    "provider": {"organization": organization},
                }
                if this_a2a_url:
                    agent_card["supportedInterfaces"] = [
                        {"url": this_a2a_url, "protocolBinding": "HTTP+JSON", "protocolVersion": "1.0"}
                    ]
                deployment: dict = {
                    "domain": domain,
                    "layer": "NETWORK_LAYER_NETWORK",
                    "region": "Dublin",
                }
                if this_a2a_url:
                    deployment["url"] = this_a2a_url
                resp = _request_json("POST", "agents", {
                    "agent_card": agent_card,
                    "fabric_profile": {
                        "agentKind": "AGENT_KIND_UTILITY_BASED",
                        "functionalScenario": scenario,
                        "deployment": deployment,
                    },
                }, context=context)
                hrid = resp.get("human_readable_id", "")
                assert hrid, f"human_readable_id missing from registration response: {resp}"
                assert re.match(r"^[a-z0-9-]+--[a-z0-9-]+-[a-z0-9]{8}$", hrid), (
                    f"human_readable_id {hrid!r} does not match expected pattern "
                    "<org-slug>--<name-slug>-<8hex>"
                )
                agents[name] = {
                    "agentId": resp["agent_id"],
                    "humanReadableId": hrid,
                    "name": agent_name,
                }
                print(f"     registered: agent_id={resp['agent_id']}  human_readable_id={hrid}")

            assert len(agents) == 3
            print(f"=== Step 1 done: {len(agents)} agents registered ===")

            _pause(f"Registered {len(agents)} agents (run_id={run_id}). Inspect the registry, then continue.")

            # Step 2: Wireless agent discovers transport agent via Fabric
            print("\n=== Step 2: Discovering Transport agent via /agents:search ===")
            search_filter = {
                "domain": "NETWORK_DOMAIN_TRANSPORT",
                "functionalScenario": "FUNCTIONAL_SCENARIO_SERVICE_PROVISIONING",
            }
            print(f"  filter: {json.dumps(search_filter)}")
            discovered = _request_json("POST", "agents:search", search_filter, context=context)
            print(f"  hits: {len(discovered) if isinstance(discovered, list) else 'n/a'}")
            print(f"  response: {json.dumps(discovered, indent=2)}")
            transport = agents["Transport Agent"]
            assert any(
                agent.get("agent_id") == transport["agentId"]
                or agent.get("human_readable_id") == transport["humanReadableId"]
                or agent.get("agent_card", {}).get("name") == transport["name"]
                for agent in discovered
            )
            print(f"  matched Transport agent: human_readable_id={transport['humanReadableId']}  name={transport['name']!r}")

            # Step 3: Wireless agent sends Task-T fault diagnosis to transport agent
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

            # Verify the Task-T metadata is correctly attached
            task_data = parse_extension_metadata(part, TASK_T_NL_URI)
            print("  Round-tripped Task-T payload (parse_extension_metadata):")
            print(json.dumps(task_data, indent=2))
            assert task_data["targetType"] == "TELECOM_TASK_TYPE_FAULT_MANAGEMENT"
            assert task_data["constraints"]["priority"] == "TASK_PRIORITY_HIGH"
            print("  Assertions passed: targetType=FAULT_MANAGEMENT, priority=HIGH")

            # Send the Task-T message to the discovered Transport Agent via Fabric
            transport_agent_id = transport["agentId"]
            a2a_message = {
                "messageId": f"msg-task-{run_id}",
                "role": "ROLE_USER",
                "parts": [part],
                "extensions": [TASK_T_NL_URI],
            }
            # Wrap the message in a JSON-RPC 2.0 envelope so the agentgateway can
            # classify the method (without `method` it logs a benign "missing field
            # method" warning per request and treats `a2a.method=unknown`). The
            # Fabric API accepts both REST and JSON-RPC bodies and proxies them
            # through unchanged; the stub auto-mirrors the response shape.
            jsonrpc_id = f"req-task-{run_id}"
            send_payload = {
                "jsonrpc": "2.0",
                "id": jsonrpc_id,
                "method": "message/send",
                "params": {"message": a2a_message},
            }

            def _extract_task_id(resp: dict) -> str | None:
                # JSON-RPC: {"jsonrpc": "2.0", "id": ..., "result": {"task": {"id": ...}}}
                # REST    : {"task": {"id": ...}}
                payload = resp.get("result") if isinstance(resp.get("result"), dict) else resp
                return ((payload.get("task") or {}).get("id")
                        or (payload.get("message") or {}).get("messageId"))

            # Fabric-routed send using humanReadableId as the agent key.
            # The Fabric's agentgateway writer renders the routing config asynchronously
            # after registration, so a freshly registered agent's URL may not be visible
            # to the gateway for a brief window — manifesting as 502 "agent has no backing
            # endpoint" even though discovery (Step 2) already shows the URL persisted.
            #   stubs_active = True  → poll up to ~10s on that specific 502; any other
            #                          error or persistent 502 is a hard failure.
            #   stubs_active = False → agents are metadata-only; tolerate 502 once.
            transport_hrid = transport["humanReadableId"]
            wireless_hrid = agents["Wireless Agent"]["humanReadableId"]
            send_headers = {
                "A2A-Extensions": TASK_T_NL_URI,
                "X-Agent-Id": wireless_hrid,
            }
            print(f"  -> POST /a2a/{transport_hrid}/message:send  (JSON-RPC; stubs_active={stubs_active})")
            print(f"     X-Agent-Id: {wireless_hrid}")
            send_resp: dict
            if stubs_active:
                attempts = 10
                for i in range(1, attempts + 1):
                    send_resp = _request_json(
                        "POST",
                        f"a2a/{transport_hrid}/message:send",
                        send_payload,
                        context=context,
                        extra_headers=send_headers,
                        tolerate_http={502},
                    )
                    if "_http_status" not in send_resp:
                        print(f"  Fabric routed send succeeded on attempt {i}/{attempts}")
                        break
                    detail = send_resp.get("_detail", "")
                    if "no backing endpoint" in detail and i < attempts:
                        print(f"  attempt {i}/{attempts}: 502 'no backing endpoint' — gateway propagating, retry in 1s")
                        time.sleep(1)
                        continue
                    pytest.fail(
                        f"Fabric routed send to {transport_hrid} failed with "
                        f"HTTP {send_resp['_http_status']} after {i} attempt(s): {detail}"
                    )
            else:
                send_resp = _request_json(
                    "POST",
                    f"a2a/{transport_hrid}/message:send",
                    send_payload,
                    context=context,
                    extra_headers=send_headers,
                    tolerate_http={502},
                )
            print(f"  Fabric response: {json.dumps(send_resp, indent=2)}")
            if "_http_status" in send_resp:
                print(f"  Note: Agent Fabric returned {send_resp['_http_status']} — agent backing endpoint not reachable in this environment")
                send_result = f"Fabric HTTP {send_resp['_http_status']}"
            else:
                fab_task_id = _extract_task_id(send_resp)
                assert fab_task_id, f"Expected task ID in Fabric send response, got: {send_resp}"
                send_result = f"Fabric id={fab_task_id}"
                print(f"  Task-T delivered via Fabric to hrid={transport_hrid}: {send_result}")

            # When a stub server is running, also deliver directly to the Transport agent's URL.
            # This proves real end-to-end task delivery independent of Fabric routing reachability.
            transport_a2a_url = agent_a2a_urls[1]
            if transport_a2a_url:
                direct_url = f"{transport_a2a_url}/message:send"
                print(f"  -> Direct POST to Transport stub: {direct_url}")
                stub_req = request.Request(
                    direct_url,
                    data=json.dumps(send_payload).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                        "A2A-Extensions": TASK_T_NL_URI,
                    },
                    method="POST",
                )
                try:
                    with request.urlopen(stub_req, timeout=5) as sresp:
                        direct_resp = json.loads(sresp.read())
                except Exception as exc:
                    pytest.fail(f"Direct delivery to stub {direct_url} failed: {exc}")
                print(f"  Stub response: {json.dumps(direct_resp, indent=2)}")
                stub_task_id = _extract_task_id(direct_resp)
                assert stub_task_id, f"Expected task ID from stub, got: {direct_resp}"
                print(f"  Task-T stub delivery confirmed: id={stub_task_id}")
                send_result = f"{send_result} | Stub direct id={stub_task_id}"

            _pause(f"Task-T sent to Transport Agent {transport_agent_id}: {send_result}. Continue to agent status checks.")

            # Step 4: Verify agent status queries work (using humanReadableId as key)
            print("\n=== Step 4: Checking operational status of registered agents ===")
            for agent in agents.values():
                status = _request_json(
                    "GET",
                    f"agents/{agent['humanReadableId']}/status",
                    context=context,
                )
                print(f"  {agent['name']!r} (hrid={agent['humanReadableId']}) -> {status.get('operational_state')}")
                assert status["operational_state"] == "AGENT_OPERATIONAL_STATE_ACTIVE"
            print("=== Step 4 done: all agents ACTIVE ===")
        finally:
            if agents:
                _pause(f"About to deregister {len(agents)} agents (run_id={run_id}). Confirm to proceed with cleanup.")
            print(f"\n=== Cleanup: deleting {len(agents)} agents ===")
            for agent in agents.values():
                print(f"  DELETE /agents/{agent['humanReadableId']}  ({agent['name']!r})")
                _delete_agent(agent["humanReadableId"], context=context)
            for srv in stub_servers:
                port = srv.server_address[1]
                srv.shutdown()
                srv.server_close()  # release the listening socket immediately
                print(f"  Stub agent server on port {port} stopped.")
