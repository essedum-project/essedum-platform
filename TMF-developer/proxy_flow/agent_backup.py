"""Agent — the worker. Streams progress as canonical A2A-T TaskStatusUpdateEvents.

Endpoints:
  POST /register   trigger self-registration with the Adapter (returns kid)
  POST /a2a        receive delegated task; respond with an SSE stream of
                   TaskStatusUpdateEvent frames (a2a.proto:296) carrying
                   states SUBMITTED -> WORKING -> WORKING -> COMPLETED.

Each SSE frame is shaped as:
  event: status-update
  data:  { task_id, context_id, status: { state, timestamp, message: { ... } }, metadata }

per the spec — state enum is TASK_STATE_* and the terminal frame uses
TASK_STATE_COMPLETED (no separate `final` boolean — terminal-ness lives
in the state value).
"""

import datetime as _dt
import json
import sys
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib import request

sys.path.insert(0, str(Path(r"/home/ubuntu/TMF/A2A-T/src/python")))

from a2a_telecom.task_t import deserialize_telecom_task, validate_telecom_task
from a2a_telecom.extension import TASK_T_NL_URI, parse_extension_metadata


#ADAPTER_URL = "http://100.88.40.47:8500"
ADAPTER_URL = "https://adapter-gcp-936770599855.us-central1.run.app"
FABRIC_REGISTRY_URI = "https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1"

AGENT_HOST = "0.0.0.0"
AGENT_PORT = 8082
AGENT_URL = f"http://{AGENT_HOST}:{AGENT_PORT}"

MY_KID: str | None = None


def _now_iso() -> str:
    """ISO-8601 UTC timestamp, second precision, with 'Z' suffix per spec example."""
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _build_status_update(
    task_id: str,
    context_id: str,
    state: str,
    text: str | None = None,
    metadata: dict | None = None,
) -> dict:
    """Construct a canonical A2A-T TaskStatusUpdateEvent (a2a.proto:296)."""
    status = {"state": state, "timestamp": _now_iso()}
    if text is not None:
        status["message"] = {
            "message_id": f"msg-{uuid.uuid4().hex[:8]}",
            "role": "ROLE_AGENT",
            "task_id": task_id,
            "context_id": context_id,
            "parts": [{"text": text}],
        }
    event: dict = {"task_id": task_id, "context_id": context_id, "status": status}
    if metadata is not None:
        event["metadata"] = metadata
    return event


def register_with_adapter() -> dict:
    agent_card = {
        "name": "Demo Agent",
        "description": "Worker agent (proxy flow, streaming); reaches Server via Adapter",
        "version": "1.0.0",
        "provider": {"organization": "infosys"},
        "skills": [{"id": "fault-diagnosis", "name": "Fault Diagnosis", "tags": ["fault", "RAN"]}],
        "supportedInterfaces": [{
            "url": "https://35-241-11-120.nip.io/",
            "protocolBinding": "HTTP+JSON",
            "protocolVersion": "1.0",
        }],
    }
    payload = {
        "agent_card": agent_card,
        "fabric_profile": {
            "agentKind": "AGENT_KIND_UTILITY_BASED",
            "functionalScenario": "FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT",
            "deployment": {
                "domain": "NETWORK_DOMAIN_RAN",
                "layer": "NETWORK_LAYER_NETWORK",
                "region": "Dublin",
                "url": "https://35-241-11-120.nip.io/",
            },
        },
    }
    _body = json.dumps(payload).encode("utf-8")
    print(f"[AGENT]   -> Adapter POST {ADAPTER_URL}/register  ({len(_body)} bytes) payload:")
    print(json.dumps(payload, indent=2))
    req = request.Request(
        f"{ADAPTER_URL}/register",
        data=_body,
        headers={"Content-Type": "application/json",
                 "A2A-Extensions": FABRIC_REGISTRY_URI},
        method="POST",
    )

    with request.urlopen(req, timeout=5) as resp:
        body = json.loads(resp.read())
    print(f"[AGENT]   Registered via Adapter  kid={body.get('kid')}  agent_id={body.get('agent_id')}")
    return body


class AgentHandler(BaseHTTPRequestHandler):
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

    def _send_sse(self, event_type: str, data: dict) -> None:
        chunk = f"event: {event_type}\ndata: {json.dumps(data)}\n\n".encode("utf-8")
        state = (data.get("status") or {}).get("state", event_type)
        print(f"[AGENT]   -> stream  event: {event_type}  state={state}  ({len(chunk)} bytes) payload:")
        print(json.dumps(data, indent=2))
        self.wfile.write(chunk)
        self.wfile.flush()

    def do_GET(self):
        if self.path == "/openapi.yaml":
            spec_path = Path(__file__).parent / "openapi-agent.yaml"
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
        global MY_KID

        if self.path == "/register":
            try:
                result = register_with_adapter()
            except Exception as exc:
                return self._reply_json(502, {"error": f"adapter unreachable: {exc}"})
            MY_KID = result.get("kid")
            return self._reply_json(200, result)

        if self.path != "/a2a":
            self.send_response(404); self.end_headers(); return

        body = self._read()
        msg = body.get("params", {}).get("message", {})
        parts = msg.get("parts", [])
        original_msg_id = msg.get("messageId", "")

        task = None
        text_parts: list[str] = []
        data_parts: list[object] = []
        raw_parts: list[dict] = []
        url_parts: list[dict] = []

        for idx, part in enumerate(parts):
            task_data = parse_extension_metadata(part, TASK_T_NL_URI)
            if task_data and task is None:
                task = deserialize_telecom_task(task_data)
                validate_telecom_task(task)

            media = part.get("media_type", "")
            if "text" in part:
                text_parts.append(part["text"])
                print(
                    f"[AGENT]            part[{idx}] type=text   "
                    f"media={media or 'text/plain':20s}  value={part['text']!r}"
                )
            elif "data" in part:
                data_parts.append(part["data"])
                preview = json.dumps(part["data"])
                if len(preview) > 120:
                    preview = preview[:117] + "..."
                print(
                    f"[AGENT]            part[{idx}] type=data   "
                    f"media={media or 'application/json':20s}  value={preview}"
                )
            elif "raw" in part:
                raw_parts.append({"filename": part.get("filename"), "size_b64": len(part["raw"])})
                print(
                    f"[AGENT]            part[{idx}] type=raw    "
                    f"media={media:20s}  filename={part.get('filename', '?')}  size_b64={len(part['raw'])}"
                )
            elif "url" in part:
                url_parts.append({"url": part["url"], "filename": part.get("filename")})
                print(
                    f"[AGENT]            part[{idx}] type=url    "
                    f"media={media:20s}  value={part['url']}"
                )
            else:
                print(f"[AGENT]            part[{idx}] type=?  unrecognized part shape")

        if task:
            priority = task.constraints.priority if task.constraints else "n/a"
            print(
                f"[AGENT]   <- Adapter  DELEGATE  "
                f"desc={task.task_description!r}  type={task.target_type}  priority={priority}"
            )
        else:
            print("[AGENT]   <- Adapter  DELEGATE  (no Task-T metadata)")

        # Allocate identifiers for this task (canonical A2A-T fields)
        task_id    = f"task-{uuid.uuid4().hex[:8]}"
        context_id = msg.get("context_id") or msg.get("contextId") or f"ctx-{uuid.uuid4().hex[:8]}"

        # Begin SSE stream — same connection carries all TaskStatusUpdateEvent frames
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        # 1) SUBMITTED — acknowledge receipt, no work yet
        self._send_sse("status-update", _build_status_update(
            task_id, context_id, "TASK_STATE_SUBMITTED",
            text="Task acknowledged",
            metadata={"in_reply_to": original_msg_id},
        ))
        print(f"[AGENT]   -> stream  TASK_STATE_SUBMITTED  task={task_id}")

        # 2) WORKING — progress update 1
        time.sleep(1)
        self._send_sse("status-update", _build_status_update(
            task_id, context_id, "TASK_STATE_WORKING",
            text="Update 1: collecting alarms from RAN OSS",
        ))
        print(f"[AGENT]   -> stream  TASK_STATE_WORKING  Update 1")

        # 3) WORKING — progress update 2
        time.sleep(1)
        self._send_sse("status-update", _build_status_update(
            task_id, context_id, "TASK_STATE_WORKING",
            text="Update 2: correlating alarms with CM and PM data",
        ))
        print(f"[AGENT]   -> stream  TASK_STATE_WORKING  Update 2")

        # 4) COMPLETED — terminal state; evidence echo travels in TaskStatusUpdateEvent.metadata
        time.sleep(1)
        self._send_sse("status-update", _build_status_update(
            task_id, context_id, "TASK_STATE_COMPLETED",
            text="Root cause: hardware fault on DUB-RAN-042 (RF unit)",
            metadata={
                "evidence": {
                    "summary": (
                        f"received {len(parts)} part(s): "
                        f"{len(text_parts)} text, {len(data_parts)} data, "
                        f"{len(raw_parts)} raw, {len(url_parts)} url"
                    ),
                    "text_parts": text_parts,
                    "data_parts": data_parts,
                    "raw_parts": raw_parts,
                    "url_parts": url_parts,
                },
            },
        ))
        print(f"[AGENT]   -> stream  TASK_STATE_COMPLETED  (stream closed)")

    def log_message(self, fmt, *args):
        pass


def main():
    server = ThreadingHTTPServer((AGENT_HOST, AGENT_PORT), AgentHandler)
    print(f"[AGENT]   Listening on {AGENT_URL}")
    print(f"[AGENT]   POST {AGENT_URL}/register   to register with the Adapter")
    print(f"[AGENT]   POST {AGENT_URL}/a2a        receives delegated tasks (SSE response)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[AGENT]   shutting down")


if __name__ == "__main__":
    main()
