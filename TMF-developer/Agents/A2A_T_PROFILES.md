# A2A-T Extension Profiles — A Beginner's Guide

A practical walkthrough of the three A2A-T extension profiles — **Task-T**,
**Event-T**, and **Negotiation-T** — covering what they are, when to use
each, and how they look in Python code.

> ℹ️ Common confusion: A2A-T has **three** profiles, not four. There is no
> "Notification-T". The word "notification" in A2A-T refers to the
> `TelecomEvent` payload delivered by **Event-T** when a subscribed
> condition fires. The base A2A protocol also has `TaskPushNotificationConfig`
> for webhook-style result delivery, but that is part of the core spec, not
> an A2A-T extension.

---

## 1. The big picture

A2A-T is a **vocabulary** that lets two agents talk to each other in a
standardised way. Each profile is one type of conversation.

Think of two coworkers at a telecom operator:

- **Alice** is a customer-care agent handling complaints.
- **Bob** is a network specialist fixing router problems.

They need to communicate, but neither should have to guess what the other
means. A2A-T gives them three fixed message formats — one for each kind of
conversation they might have:

| Real-world analogy | A2A-T profile |
|---|---|
| Sending Bob a ticket / structured email | **Task-T** |
| Bob subscribing to Slack alerts | **Event-T** |
| Back-and-forth email thread to clarify scope | **Negotiation-T** |

You can mix them. A realistic shift might look like:

1. Bob **subscribes via Event-T** at start of shift: "alert me on critical
   IP backbone faults."
2. Later, a fault happens → Bob receives a **TelecomEvent** notification.
3. Alice sees the same fault and sends Bob a **Task-T**: "fix this before
   the SLA breaches."
4. Bob isn't sure the alternate path has capacity, so he opens a
   **Negotiation-T (FEASIBILITY)**: "can you confirm TRK-11 has 500 Mbps
   free?"
5. Alice replies via Negotiation-T: "confirmed, 4.5 Gbps headroom."
6. Bob completes the work and returns a Task-T result.

---

## 2. The three profiles at a glance

| Profile | One-line purpose | When to use |
|---|---|---|
| **Task-T** | Wrap a delegated task with telecom-domain metadata | One agent asks another to do work |
| **Event-T** | Subscribe to network conditions and receive notifications | An agent needs to *react* to things, not constantly poll |
| **Negotiation-T** | Multi-round clarification or data exchange | The initial task isn't self-contained |

### How they all look on the wire

Every profile uses the same embedding pattern:

```
A2A message
└── parts[i]
    └── metadata
        └── <extension URI>   ← profile data lives here
```

And the sender sets one HTTP header so the receiver knows which profiles
are in play:

```
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/task-t/nl/v1
```

The Python package gives you helpers for the embedding part:
`set_extension_metadata(part, uri, data)` puts data in;
`parse_extension_metadata(part, uri)` reads it back out.

---

## 3. Common setup

All the examples below share this preamble:

```python
import sys
from pathlib import Path

# Make a2a_telecom importable from a standalone script
sys.path.insert(0, str(Path("A2A-T/src/python")))

from a2a_telecom.extension import (
    TASK_T_NL_URI, EVENT_T_NL_URI, NEGOTIATION_T_NL_URI,
    set_extension_metadata, parse_extension_metadata,
)
```

(Inside `Agents/` the path insertion happens automatically — see
[Agents/triaging_agent/card.py](triaging_agent/card.py).)

---

## 4. Task-T — "Hey, can you do this thing?"

### The mental model

Sending someone a Jira ticket. You give them:

- **What** to do
- **What kind** of work it is (so they can route it)
- **What** it's about (target object)
- **Where** in the network
- **How urgent**
- **By when**
- **What** answer format you want back

### When to use Task-T

This is the **most common** profile. Use it any time one agent needs
another to do something specific. ~90% of agent-to-agent traffic is a
Task-T.

In our codebase, the [Network Triaging Agent](triaging_agent/agent.py)
receives a Task-T request from Infovista — that's how it gets the
`InvestigateServiceDegradation` job kicked off.

### Sender side — building and sending a task

```python
from a2a_telecom.task_t import (
    TelecomTask, TelecomTaskType, TargetObject, TaskConstraints,
    TaskPriority, EnvironmentalInfo, NetworkDomain, NetworkLayer,
    serialize_telecom_task,
)

# 1. Build the task envelope
task = TelecomTask(
    task_description="Diagnose latency degradation on BIP-VIDEO-001",
    target_type=TelecomTaskType.FAULT_MANAGEMENT,
    target_object=TargetObject(
        identifier="BIP-VIDEO-001",
        object_type="Service",
        attributes={"customerId": "ENT-001",
                    "slaProfile": "SLA-BIP-VIDEO-PLAT"},
    ),
    environmental_info=EnvironmentalInfo(
        event_time="2026-05-25T09:00:00Z",
        domains=[NetworkDomain.IP, NetworkDomain.TRANSPORT],
        network_layer=NetworkLayer.NETWORK,
    ),
    constraints=TaskConstraints(
        priority=TaskPriority.HIGH,
        time_limit="PT4H",          # ISO 8601 duration: 4 hours
    ),
)

# 2. Wrap it into an A2A message part
part = {"text": "Please investigate."}
set_extension_metadata(part, TASK_T_NL_URI, serialize_telecom_task(task))

# 3. POST it to the receiving agent
import httpx
httpx.post(
    "http://127.0.0.1:8086/a2a/message",
    json={"message": {"role": "user", "parts": [part]}},
    headers={"A2A-Extensions": TASK_T_NL_URI},
)
```

### Receiver side — parsing and routing a task

```python
from fastapi import FastAPI, Request
from a2a_telecom.task_t import (
    deserialize_telecom_task, validate_telecom_task, route_by_task_type,
)

app = FastAPI()

@app.post("/a2a/message")
async def handle(req: Request):
    body = await req.json()
    parts = body["message"]["parts"]

    # Pull the Task-T metadata back out
    task_data = parse_extension_metadata(parts[0], TASK_T_NL_URI)
    task = deserialize_telecom_task(task_data)
    validate_telecom_task(task)

    # Route by the eTOM task type
    handler = route_by_task_type(task)    # e.g. "fault_management"
    if handler == "fault_management":
        return {"status": "investigating",
                "target": task.target_object.identifier}
```

### Key Task-T fields to remember

| Field | Meaning |
|---|---|
| `task_description` | Free-text. **Required** — only mandatory field |
| `target_type` | eTOM enum: FAULT_MANAGEMENT, COMPLAINT_HANDLING, PERFORMANCE_OPTIMIZATION, ENERGY_EFFICIENCY, etc. |
| `target_object.identifier` | The thing the task is about (ticket id, cell site name, service id) |
| `environmental_info.domains[]` | Where in the network: RAN, TRANSPORT, CORE, IP |
| `constraints.priority` | HIGH / MEDIUM / LOW |
| `constraints.time_limit` | ISO 8601 duration string, e.g. `"PT2H"` |

---

## 5. Event-T — "Ping me when X happens"

### The mental model

Setting up a Google Alert or a YouTube channel subscription. You're not
asking for work right now. You're saying:

> "If condition X ever happens, please tell me about it."

### When to use Event-T

When an agent needs to be **reactive** to network conditions. Without
Event-T, agents have to poll ("anything new yet?" — wasteful). With
Event-T, the publisher pushes a notification as soon as the trigger fires.

Real example: today, our [Triaging Agent](triaging_agent/agent.py) polls
`getAlarms` whenever it gets a task. With Event-T it could subscribe once
and receive alarm notifications the instant they appear.

### Event-T has two distinct message types

| Type | When sent | What it carries |
|---|---|---|
| `EventSubscription` | Once, by the subscriber | "Here's what I'm interested in" |
| `TelecomEvent` | Every time the trigger fires | The actual notification |

### Subscriber side — register interest (sent once)

```python
from a2a_telecom.event_t import (
    EventSubscription, TelecomEventSubject, NotificationCondition,
    AssociatedObject, serialize_event_subscription,
)
from a2a_telecom.task_t import NetworkDomain

subscription = EventSubscription(
    subscription_instructions=(
        "Notify me when a cell site goes critical in the Mumbai cluster"
    ),
    event_subject=TelecomEventSubject.INCIDENT,
    notification_conditions=[
        NotificationCondition(parameter="severity", threshold=">= CRITICAL"),
        NotificationCondition(parameter="domain",   threshold="== RAN"),
    ],
    associated_objects=[
        AssociatedObject(identifier="MUM-RAN-12",
                         object_type="CellSite",
                         domain=NetworkDomain.RAN),
        AssociatedObject(identifier="MUM-RAN-15",
                         object_type="CellSite",
                         domain=NetworkDomain.RAN),
    ],
    reporting_format="application/json",
)

part = {"text": "Subscribing to RAN incidents."}
set_extension_metadata(part, EVENT_T_NL_URI,
                       serialize_event_subscription(subscription))

import httpx
httpx.post(
    "http://monitoring-agent:8090/subscriptions",
    json={"message": {"role": "user", "parts": [part]}},
    headers={"A2A-Extensions": EVENT_T_NL_URI},
)
```

### Publisher side — emit a notification (sent on every trigger)

```python
from a2a_telecom.event_t import (
    TelecomEvent, TelecomEventSubject, AssociatedObject,
    serialize_telecom_event,
)
from a2a_telecom.task_t import NetworkDomain

event = TelecomEvent(
    event_id="evt-2026-05-25-001",
    subject=TelecomEventSubject.INCIDENT,
    event_time="2026-05-25T09:05:00Z",
    summary="Cell site MUM-RAN-12 went DOWN",
    severity="CRITICAL",
    affected_objects=[
        AssociatedObject(identifier="MUM-RAN-12",
                         object_type="CellSite",
                         domain=NetworkDomain.RAN),
    ],
    event_data={"reason": "BBU power failure",
                "impacted_users": 3200},
    subscription_id="sub-abc123",   # echoes the subscriber's session id
)

part = {"text": event.summary}
set_extension_metadata(part, EVENT_T_NL_URI, serialize_telecom_event(event))

import httpx
httpx.post(
    "http://subscriber:8086/events/inbox",
    json={"message": {"role": "agent", "parts": [part]}},
    headers={"A2A-Extensions": EVENT_T_NL_URI},
)
```

### Subscriber side — receive notifications

```python
from a2a_telecom.event_t import deserialize_telecom_event

@app.post("/events/inbox")
async def inbox(req: Request):
    body = await req.json()
    part = body["message"]["parts"][0]

    evt_data = parse_extension_metadata(part, EVENT_T_NL_URI)
    event = deserialize_telecom_event(evt_data)

    if event.severity == "CRITICAL":
        # React — maybe issue a Task-T to a remediation agent
        print(f"🚨 {event.summary} at {event.event_time}")

    return {"received": True}
```

### Available `TelecomEventSubject` values

`INCIDENT`, `ENERGY_EFFICIENCY`, `PERFORMANCE`, `SECURITY`, `CONFIGURATION`,
`SERVICE_DELIVERY`, `COMPLAINT_HANDLING`.

---

## 6. Negotiation-T — "Wait, can we clarify?"

### The mental model

A back-and-forth email thread before either side commits. Examples:

> Alice: "Can you fix the Contoso issue?"
> Bob: "Sure — which of their three services?"
> Alice: "BIP-VIDEO-001."
> Bob: "I'll need their SLA tier first."
> Alice: "Sending it now."
> Bob: "Got it. Starting."

That whole exchange is what Negotiation-T standardises.

### Three sub-types

Pick one per message via the `negotiation_type` enum:

| Sub-type | What it asks | Who initiates |
|---|---|---|
| **TARGET** | "What exactly do you mean?" — goal disambiguation | Executor → Requester |
| **FEASIBILITY** | "Can you actually do this with the given constraints?" | Requester → Executor |
| **INFORMATION** | "Send me supplementary data before / during execution" | Executor → Requester |

State machine of a session: `PENDING → IN_PROGRESS → COMPLETED | REJECTED`.

### TARGET — clarify scope

```python
from a2a_telecom.negotiation_t import (
    Negotiation, NegotiationType, TargetNegotiation,
    serialize_negotiation,
)

negotiation = Negotiation(
    negotiation_type=NegotiationType.TARGET,
    target_negotiation=TargetNegotiation(
        original_objective="Fix the video quality for Contoso",
        objective_recognition=(
            "I understand you want video quality restored, but Contoso "
            "has 3 active video services (BIP-VIDEO-001, -002, -003)."
        ),
        objective_confirmation="Which service should I prioritise?",
        follow_up_information=(
            "If all three, what's the order? If just one, which?"
        ),
    ),
)

part = {"text": "Need clarification before I proceed."}
set_extension_metadata(part, NEGOTIATION_T_NL_URI,
                       serialize_negotiation(negotiation))
# ... send back to the original requester ...
```

### FEASIBILITY — check if the work is doable

```python
from a2a_telecom.negotiation_t import FeasibilityNegotiation

negotiation = Negotiation(
    negotiation_type=NegotiationType.FEASIBILITY,
    feasibility_negotiation=FeasibilityNegotiation(
        feasibility_confirmation=(
            "Can you complete an MPLS-TE reroute in under 30 seconds?"
        ),
        task_information=(
            "Standard MPLS-TE-CONGEST-REROUTE playbook. "
            "RSVP-TE make-before-break."
        ),
        constraints="Cannot exceed 2s of traffic loss during switchover.",
        output_format="JSON with operationId + convergenceSeconds.",
    ),
)

part = {"text": "Pre-flight feasibility check."}
set_extension_metadata(part, NEGOTIATION_T_NL_URI,
                       serialize_negotiation(negotiation))
```

### INFORMATION — request supplementary data

```python
from a2a_telecom.negotiation_t import InformationNegotiation

negotiation = Negotiation(
    negotiation_type=NegotiationType.INFORMATION,
    information_negotiation=InformationNegotiation(
        information_supplement_request=(
            "Before I run RCA I need additional context."
        ),
        required_information_items=[
            "SLA tier for customer ENT-001",
            "Last-known-good QoS policy snapshot",
            "Topology graph for BACKBONE-TRK-07-segment",
        ],
        output_format_specification="application/json",
    ),
)

part = {"text": "Requesting context."}
set_extension_metadata(part, NEGOTIATION_T_NL_URI,
                       serialize_negotiation(negotiation))
```

### Receiver side — handle and respond

```python
from a2a_telecom.negotiation_t import deserialize_negotiation, NegotiationType

@app.post("/negotiate")
async def negotiate(req: Request):
    body = await req.json()
    part = body["message"]["parts"][0]

    neg_data = parse_extension_metadata(part, NEGOTIATION_T_NL_URI)
    neg = deserialize_negotiation(neg_data)

    if neg.negotiation_type == NegotiationType.TARGET:
        # Answer the disambiguation question
        question = neg.target_negotiation.objective_confirmation
        return {"answer": "Priority is BIP-VIDEO-001."}

    if neg.negotiation_type == NegotiationType.INFORMATION:
        # Provide the requested data
        items = neg.information_negotiation.required_information_items
        return {"data": {item: "..." for item in items}}

    if neg.negotiation_type == NegotiationType.FEASIBILITY:
        # Confirm or reject the proposed work
        return {"feasible": True, "note": "Convergence typically 2s."}
```

---

## 7. A combined flow — using all three together

A realistic supervisor agent that subscribes to alarms, asks for context,
then delegates work:

```python
# --- Startup: subscribe via Event-T ------------------------------------
subscription = EventSubscription(
    subscription_instructions="Notify me of critical IP backbone faults",
    event_subject=TelecomEventSubject.INCIDENT,
    notification_conditions=[
        NotificationCondition(parameter="severity", threshold=">= CRITICAL")
    ],
)
register_subscription(subscription)

# --- An event arrives --------------------------------------------------
@app.post("/events/inbox")
async def on_event(req):
    event = deserialize_telecom_event(
        parse_extension_metadata((await req.json())["message"]["parts"][0],
                                  EVENT_T_NL_URI))

    if event.severity != "CRITICAL":
        return {"received": True}

    # Need more context first → Negotiation-T (INFORMATION)
    neg = Negotiation(
        negotiation_type=NegotiationType.INFORMATION,
        information_negotiation=InformationNegotiation(
            information_supplement_request="Need customer SLA tier",
            required_information_items=["slaProfile", "customerId"],
        ),
    )
    sla = await ask_oss(neg)

    # Now delegate the work → Task-T
    task = TelecomTask(
        task_description=(
            f"Apply remediation for {event.affected_objects[0].identifier}"
        ),
        target_type=TelecomTaskType.FAULT_REPAIR,
        constraints=TaskConstraints(priority=TaskPriority.HIGH),
    )
    await dispatch_task(task)
    return {"received": True}
```

---

## 8. Cheat sheet

### Imports

```python
# Common
from a2a_telecom.extension import (
    TASK_T_NL_URI, EVENT_T_NL_URI, NEGOTIATION_T_NL_URI,
    set_extension_metadata, parse_extension_metadata,
)

# Task-T
from a2a_telecom.task_t import (
    TelecomTask, TelecomTaskType, TargetObject, TaskConstraints,
    TaskPriority, EnvironmentalInfo, NetworkDomain, NetworkLayer,
    serialize_telecom_task, deserialize_telecom_task,
    validate_telecom_task, route_by_task_type,
)

# Event-T
from a2a_telecom.event_t import (
    EventSubscription, TelecomEvent, TelecomEventSubject,
    NotificationCondition, AssociatedObject,
    serialize_event_subscription, deserialize_event_subscription,
    serialize_telecom_event, deserialize_telecom_event,
)

# Negotiation-T
from a2a_telecom.negotiation_t import (
    Negotiation, NegotiationType,
    TargetNegotiation, FeasibilityNegotiation, InformationNegotiation,
    serialize_negotiation, deserialize_negotiation,
)
```

### Three-step pattern (every profile)

```python
# 1. Build the data class
obj = TelecomTask(...) | EventSubscription(...) | TelecomEvent(...) | Negotiation(...)

# 2. Drop it into a part's metadata
part = {"text": "..."}
set_extension_metadata(part, <URI>, <serialize-fn>(obj))

# 3. Send the A2A message with the right header
httpx.post(url, json={"message": {"role": "user", "parts": [part]}},
           headers={"A2A-Extensions": <URI>})
```

### Which profile for which intent

| Intent | Profile | Sub-type / message |
|---|---|---|
| Ask another agent to do work | **Task-T** | `TelecomTask` |
| Want to be alerted on a condition | **Event-T** | `EventSubscription` |
| Notify subscribers a condition fired | **Event-T** | `TelecomEvent` |
| Clarify what was asked | **Negotiation-T** | `TARGET` |
| Confirm the work is doable | **Negotiation-T** | `FEASIBILITY` |
| Request supplementary data | **Negotiation-T** | `INFORMATION` |

### Extension URIs

```
TASK_T_NL_URI         = "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1"
EVENT_T_NL_URI        = "https://github.com/a2a-t/extensions-telecom/event-t/nl/v1"
NEGOTIATION_T_NL_URI  = "https://github.com/a2a-t/extensions-telecom/negotiation-t/nl/v1"
```

There are also `*-3gpp-intent/v19` variants for structured 3GPP intent
mode, but the natural-language variants above are what the examples in
this repo use.

---

## 9. Where to look in this repo

| What | Where |
|---|---|
| The three profile modules | [A2A-T/src/python/a2a_telecom/task_t.py](../A2A-T/src/python/a2a_telecom/task_t.py), [event_t.py](../A2A-T/src/python/a2a_telecom/event_t.py), [negotiation_t.py](../A2A-T/src/python/a2a_telecom/negotiation_t.py) |
| Extension URI constants + `set/parse_extension_metadata` | [A2A-T/src/python/a2a_telecom/extension.py](../A2A-T/src/python/a2a_telecom/extension.py) |
| Task-T example agent | [A2A-T/examples/fault_diagnosis_agent/agent.py](../A2A-T/examples/fault_diagnosis_agent/agent.py) |
| Event-T + Task-T combined | [A2A-T/examples/energy_optimization_agent/agent.py](../A2A-T/examples/energy_optimization_agent/agent.py) |
| Negotiation-T usage in a complaint flow | [A2A-T/examples/complaint_handling_agent/agent.py](../A2A-T/examples/complaint_handling_agent/agent.py) |
| Live use of Task-T in our supervisor | [Agents/triaging_agent/agent.py](triaging_agent/agent.py) (`/a2a/message`) |
| Live construction of the A2A-T request | [Agents/run_demo.py](run_demo.py) (`build_a2a_request`) |
