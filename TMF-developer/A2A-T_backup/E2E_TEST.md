# E2E Test

This repository includes a live end-to-end Fabric test for the cross-domain
fault-management scenario:

```text
src/python/tests/test_fabric_e2e.py
```

The test uses the running Agent Fabric API at:

```text
https://agent-fabric-api.boyle-rc.org/
```

## Prerequisites

- Python 3.10 or newer.
- Network access to `https://agent-fabric-api.boyle-rc.org/`.
- An unencrypted PEM bundle containing the client certificate, private key, and
  CA chain required for mTLS.

Set the PEM bundle path with:

```bash
export A2AT_CLIENT_CERT_BUNDLE=/path/to/client-bundle.pem
```

The bundle must be readable by Python's `ssl` module. The test uses it for both
server trust and client certificate presentation.

### Optional: real agent stub servers (`A2AT_AGENT_BASE_URL`)

By default the test agents are metadata-only registrations — the Fabric routes
the Task-T message to the agent's backing endpoint, gets a 502, and logs it as
a known limitation. To eliminate the 502 and verify actual message delivery,
start one or more real stub servers on a host that is publicly reachable from
`agent-fabric-api.boyle-rc.org` and set:

```bash
# Single URL — all three agents share one stub on one port (backwards compat)
export A2AT_AGENT_BASE_URL=http://<public-ip>:<port>
# example: export A2AT_AGENT_BASE_URL=http://agent1.boyle-rc.org:19100

# Comma-separated — one stub per agent on its own port
# Positional: 1st=Wireless, 2nd=Transport, 3rd=Core. Trailing slots stay
# metadata-only when fewer than 3 URLs are provided.
export A2AT_AGENT_BASE_URL=http://<ip>:19100,http://<ip>:19101,http://<ip>:19102
```

**Requirements when set:**
- Every URL in the list must include an explicit port.
- **Every** port must be open inbound from the Fabric API host. Three URLs =
  three open ports.
- The test spins up a lightweight HTTP stub per unique port automatically; no
  external server is needed.
- At most 3 URLs may be provided (one per agent role).

When `A2AT_AGENT_BASE_URL` is set (any number of URLs) the test registers each
agent with its own `deployment.url` and `supportedInterfaces[0].url`, and a
502 from the Fabric on the routed Task-T send is a hard test failure rather
than a tolerated warning.

The Fabric's agentgateway writer renders its routing config asynchronously
after registration. The first attempt at `/a2a/{humanReadableId}/message:send` immediately
after registering can return 502 `"agent has no backing endpoint"` even
though discovery already shows the URL persisted. The test polls on that
specific 502 with a 1 s × 10 attempt budget; transient retries are normal,
a persistent 502 fails the test.

## Install Test Dependencies

Create and activate a local virtual environment:

```bash
python -m venv .venv
source .venv/bin/activate
```

Install the Python package with development dependencies:

```bash
python -m pip install -e "src/python[dev]"
```

## Run The Test

From the repository root:

```bash
A2AT_CLIENT_CERT_BUNDLE=/path/to/client-bundle.pem \
.venv/bin/python -m pytest -q -s src/python/tests/test_fabric_e2e.py
```

Flag reference:

- `-q` — quiet output. Pytest prints one character per test instead of a full
  per-test summary line. Drop it for verbose output.
- `-s` — disables pytest's stdout/stdin capture. **Required**, because the test
  pauses for interactive confirmation (see below); without `-s`, the prompts
  are swallowed and the test fails with a stdin-unavailable error.

## What The Test Does

The test runs a single scenario, `TestCrossDomainFaultManagement.test_full_scenario`,
through the following steps:

- **Setup**
  - Loads the mTLS bundle from `A2AT_CLIENT_CERT_BUNDLE` and builds an SSL
    context that uses the system CA store for server verification and the
    bundle for client certificate presentation.
  - Generates a short random `run_id` used to make message IDs and JSON-RPC
    request IDs unique across concurrent runs (agent names are fixed — no
    run ID is embedded in them).

- **Step 1 — Register three domain agents**
  - `POST /agents` for each of:
    - Wireless/RAN agent — `"Wireless Agent E2E"` (`NETWORK_DOMAIN_RAN`,
      `FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT`, provider `Huawei`)
    - Transport agent — `"Transport Agent E2E"` (`NETWORK_DOMAIN_TRANSPORT`,
      `FUNCTIONAL_SCENARIO_SERVICE_PROVISIONING`, provider `Infosys`)
    - Core agent — `"Core Agent E2E"` (`NETWORK_DOMAIN_CORE`,
      `FUNCTIONAL_SCENARIO_SERVICE_ASSURANCE`, provider `Infovista`)
  - Each registration sends an `agent_card` (name, description, version,
    `provider.organization`) and a `fabric_profile` (agent kind, functional
    scenario, deployment domain/layer/region). When stub servers are active,
    `agent_card.supportedInterfaces` includes the stub URL with
    `protocolBinding: "HTTP+JSON"` and `protocolVersion: "1.0"`.
  - Asserts that the response contains a `human_readable_id` matching the
    pattern `<org-slug>--<name-slug>-<8hex>` (e.g.
    `huawei--wireless-agent-e2e-a1b2c3d4`).
  - Stores both `agent_id` and `humanReadableId` for each agent; all
    downstream steps use `humanReadableId` as the routing key.

- **Pause #1 — after registration**
  - Waits for the user to inspect the live registry and press Enter to
    continue (or type `abort` to stop).

- **Step 2 — Discover the Transport agent**
  - `POST /agents:search` filtered by
    `domain=NETWORK_DOMAIN_TRANSPORT` and
    `functionalScenario=FUNCTIONAL_SCENARIO_SERVICE_PROVISIONING`.
  - Asserts the Transport agent registered in Step 1 appears in the result
    (matched by `agent_id`, `human_readable_id`, or name).

- **Step 3 — Build, verify, and send a Task-T message**
  - Constructs a `TelecomTask` for fault correlation on link
    `DUB-TRN-042` with priority `HIGH`.
  - Attaches the serialized Task-T payload to a message part using the
    `TASK_T_NL_URI` extension metadata.
  - Reads it back and asserts the `targetType` is
    `TELECOM_TASK_TYPE_FAULT_MANAGEMENT` and the priority is
    `TASK_PRIORITY_HIGH`.
  - Wraps the message in a JSON-RPC 2.0 envelope
    (`method: "message/send"`, `params: {message: ...}`) so the
    agentgateway classifies the method correctly instead of logging
    `a2a.method=unknown`.
  - Submits the envelope to the discovered Transport Agent via
    `POST /a2a/{transport_hrid}/message:send`, using the Transport agent's
    `humanReadableId` as the routing key. The request includes two headers:
    - `A2A-Extensions: {TASK_T_NL_URI}` — signals the Task-T extension.
    - `X-Agent-Id: {wireless_hrid}` — identifies the sender (Wireless
      agent's `humanReadableId`) so the Fabric can populate `from_agent`
      in the persisted message row.
  - When stub servers are running, also POSTs the same envelope
    directly to the Transport stub's URL to prove end-to-end delivery
    independent of the Fabric routing layer. Asserts a task ID in the
    response (`result.task.id` for JSON-RPC, `task.id` for REST).
  - 502 handling depends on whether stubs are active:
    - **Stubs active** (`A2AT_AGENT_BASE_URL` set): on 502
      `"agent has no backing endpoint"`, the test retries with 1 s × 10
      backoff to absorb the gateway-propagation race; any other error
      or a persistent 502 fails the test.
    - **Metadata-only** (`A2AT_AGENT_BASE_URL` unset): the test agents
      have no real backing process, so a 502 is logged as an expected
      limitation and the test continues to Step 4.

- **Pause #2 — after Task-T verification**
  - Waits for the user to inspect the built Task-T payload or any side
    effects before proceeding to status checks.

- **Step 4 — Check agent status**
  - `GET /agents/{humanReadableId}/status` for each of the three registered
    agents.
  - Asserts the `operational_state` is `AGENT_OPERATIONAL_STATE_ACTIVE`.

- **Pause #3 — before cleanup**
  - In the `finally` block, prompts the user before deletion so the agents
    can stay live for additional manual inspection if needed.

- **Cleanup**
  - `DELETE /agents/{humanReadableId}` for each registered agent. `404`
    responses are ignored so partial-failure runs still tear down cleanly.
  - Stops every stub server started during setup and closes its
    listening socket so the ports are released immediately.

## Interactive Pauses

The test pauses three times and waits for you to press **Enter** before
continuing:

1. **After agent registration** — the three agents are live in the Fabric
   registry. Use this window to inspect them through the API, the UI, or any
   other tooling before the test proceeds to discovery and Task-T messaging.
2. **After Task-T delivery** — the Task-T fault-management message has been
   built, locally verified, and submitted to the Transport Agent via the
   Fabric. The pause message displays the returned task or message ID. Use
   this window to inspect the task in the registry before the test moves on
   to per-agent status checks.
3. **Before deregistration** — the test has finished its assertions and is
   about to clean up. Press Enter to delete the temporary agents, or type
   `abort` to stop the test (the cleanup pause still runs after an earlier
   pause is aborted, so you can confirm cleanup independently).

At either prompt, typing `abort` (and pressing Enter) marks the test as failed
and stops further work for that step.

These pauses make the run interactive, so the test cannot be executed
unattended. To run without pauses, comment out the `_pause(...)` calls in
`src/python/tests/test_fabric_e2e.py`.

## Common Failures

If `A2AT_CLIENT_CERT_BUNDLE` is not set, the test fails before contacting the
API.

If the PEM bundle is missing, encrypted, incomplete, or not trusted by the API,
the test fails during TLS setup or the HTTPS request.

If the API is unavailable or the certificate is unauthorized, the test fails
with the HTTP or TLS error returned by the live service.
