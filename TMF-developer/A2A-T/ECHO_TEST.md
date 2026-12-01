# Echo Test

This repository includes a live Fabric echo test that registers a temporary
Wireless agent, discovers the live CRM Agent, sends it a Task-T message through
the Fabric, and then deregisters the temporary Wireless agent.

```text
tests/fabric_echo.py
```

The test targets the running Agent Fabric API at:

```text
https://agent-fabric-api.boyle-rc.org/
```

## Prerequisites

- Python 3.10 or newer.
- Network access to `https://agent-fabric-api.boyle-rc.org/`.
- A live `CRM Agent` registered in the Fabric.
- Provider TLS certificates and the intermediate CA certificate on the test
  host, at the exact paths the script expects. These files exist on `boyle-rc`.

| File | Path |
|------|------|
| Intermediate CA cert | `/opt/ca/intermediate/certs/intermediate.cert.pem` |
| Test-Provider-1 cert | `/opt/ca/intermediate/certs/Test-Provider-1.cert.pem` |
| Test-Provider-1 key  | `/opt/ca/intermediate/private/Test-Provider-1.key.pem` |

There is no environment variable to configure. The script derives everything
from those fixed paths. If any file is missing, it prints `SKIP` and exits with
status code 0.

## Install Test Dependencies

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e "src/python[dev]"
```

## Run The Test

From the repository root on `boyle-rc`:

```bash
.venv/bin/python tests/fabric_echo.py
```

Run it from an interactive terminal. The script pauses three times for manual
inspection and approval.

## What The Test Does

The script runs `run_echo_scenario()` through four steps.

### Step 1 — Register the Wireless agent

The script registers a temporary Wireless agent named:

```text
Wireless Agent Echo <run_id>
```

The registration uses Test-Provider-1 mTLS credentials and a JWS-signed
AgentCard, following the same registration pattern used by `tests/fabric_e2e.py`.

The script prints the full registration response, including the generated
`agent_id` and `kid`.

### Pause 1 — inspect the Wireless agent

The script waits for Enter before continuing. Use this pause to verify that the
temporary Wireless agent is visible in the Fabric registry.

Typing `abort` stops the script and leaves the registered agent in place for
manual inspection.

### Step 2 — Search for CRM Agent

The script searches the Fabric for an agent whose `agent_card.name` is exactly:

```text
CRM Agent
```

It first tries the Fabric-T `query` filter and then falls back to the OpenAPI
`Search` filter. The script prints the search response and the selected CRM
agent routing key.

### Pause 2 — inspect the CRM search result

The script waits for Enter before sending the message. Use this pause to verify
that the selected CRM Agent is the expected target.

Typing `abort` stops the script and leaves the temporary Wireless agent in
place for manual inspection.

### Step 3 — Send a Task-T echo message

The script builds a `TelecomTask` with:

- `target_type = TELECOM_TASK_TYPE_FAULT_MANAGEMENT`
- `priority = TASK_PRIORITY_HIGH`
- a task description containing the run ID

It attaches the serialized Task-T payload to an A2A message part under:

```text
https://github.com/a2a-t/extensions-telecom/task-t/nl/v1
```

Then it sends the message through the Fabric:

```http
POST /a2a/{crm_kid}/message:send
X-Agent-Id: {wireless_agent_id}
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/task-t/nl/v1
```

The script prints the request payload and the CRM Agent response.

### Pause 3 — inspect the CRM response

After receiving the CRM Agent response, the script waits for Enter before
cleanup. Use this pause to inspect the response and any Fabric or agent logs.

Typing `abort` stops the script before cleanup and leaves the temporary Wireless
agent in place.

### Step 4 — Deregister the Wireless agent

After approval, the script deletes the temporary Wireless agent:

```http
DELETE /agents/{wireless_kid}
```

It then exits with a success message.

## Common Failures

| Symptom | Cause |
|---------|-------|
| Script prints `SKIP` | Provider cert files not found — not on `boyle-rc` |
| Script refuses to start | It is not running in an interactive terminal |
| `No agent named 'CRM Agent' found` | CRM Agent is not registered or has a different AgentCard name |
| `400 x5c_chain_invalid` | Provider cert not issued by the Fabric trust bundle |
| `409 Conflict` on `POST /agents` | A temporary Wireless agent with the same generated name already exists |
| `500` on `message:send` | The CRM Agent upstream returned an internal error; inspect CRM and Fabric logs |
