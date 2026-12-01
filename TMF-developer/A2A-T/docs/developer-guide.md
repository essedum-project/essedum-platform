# A2A-T Developer Guide

This guide explains how to use A2A-T in your telecom agent implementation using the Python reference library.

## 1. Installation

```bash
pip install -e src/python/
# With dev dependencies:
pip install -e "src/python/[dev]"
```

## 2. Agent Card Configuration

Declare A2A-T extension support in your Agent Card using `TelecomAgentProfile`:

```python
from a2a_telecom.agent_card import TelecomAgentProfile, build_agent_card
from a2a_telecom.task_t import NetworkDomain, NetworkLayer, CollaborationPattern
from a2a_telecom.extension import TASK_T_NL_URI, EVENT_T_NL_URI, NEGOTIATION_T_NL_URI

# Define your telecom profile
profile = TelecomAgentProfile(
    management_domains=[NetworkDomain.RAN],
    network_layer=NetworkLayer.NETWORK,
    vendor="Zenith5G Solutions",
    supported_patterns=[
        CollaborationPattern.HIERARCHICAL,
        CollaborationPattern.FEDERATED,
    ],
    etom_processes=["1.1.1.1"],
)

# Build Agent Card with A2A-T extensions
base_card = {
    "name": "Wireless Domain Agent",
    "description": "Manages wireless network domain",
    "version": "1.0.0",
    "skills": [
        {"id": "fault-mgmt", "name": "Wireless Fault Management",
         "description": "Diagnose and repair faults in the wireless/RAN domain",
         "tags": ["fault", "wireless", "RAN"]},
    ],
}

card = build_agent_card(
    base_card, profile,
    extensions={TASK_T_NL_URI, EVENT_T_NL_URI, NEGOTIATION_T_NL_URI},
)
```

## 3. Sending Telecom Tasks (Task-T)

### 3.1 Constructing a Task

```python
from a2a_telecom.task_t import (
    TelecomTask, TelecomTaskType, TargetObject, EnvironmentalInfo,
    TaskConstraints, TaskPriority, ExpectedOutput, InteractionMode,
    NetworkDomain, NetworkLayer, serialize_telecom_task, validate_telecom_task,
)
from a2a_telecom.extension import TASK_T_NL_URI, set_extension_metadata

task = TelecomTask(
    task_description="Diagnose fault on cell site DUB-RAN-042",
    target_type=TelecomTaskType.FAULT_MANAGEMENT,
    target_object=TargetObject(
        identifier="INC-2026-001234",
        object_type="incident",
        description="Cell site DUB-RAN-042 reporting degraded signal",
    ),
    environmental_info=EnvironmentalInfo(
        event_time="2026-04-02T10:15:00Z",
        location="Dublin, Ireland",
        domains=[NetworkDomain.RAN],
        network_layer=NetworkLayer.NETWORK,
    ),
    constraints=TaskConstraints(
        priority=TaskPriority.HIGH,
        time_limit="PT2H",
    ),
    expected_output=ExpectedOutput(
        format_description="Root cause analysis with repair recommendations",
    ),
    interaction_mode=InteractionMode.NATURAL_LANGUAGE,
)

# Validate
validate_telecom_task(task)

# Serialize and attach to A2A message part
task_data = serialize_telecom_task(task)
part = {"text": "Diagnose fault on cell site DUB-RAN-042"}
set_extension_metadata(part, TASK_T_NL_URI, task_data)
```

### 3.2 Setting the Extensions Header

```python
from a2a_telecom.extension import build_extensions_header

headers = {
    "Content-Type": "application/json",
    "A2A-Extensions": build_extensions_header({TASK_T_NL_URI}),
}
```

### 3.3 Receiving and Processing Tasks

```python
from a2a_telecom.extension import get_active_extensions, parse_extension_metadata
from a2a_telecom.task_t import deserialize_telecom_task, route_by_task_type

# Check which extensions are active
active = get_active_extensions(request_headers)

if TASK_T_NL_URI in active:
    # Extract Task-T metadata from message part
    task_data = parse_extension_metadata(part, TASK_T_NL_URI)
    if task_data:
        task = deserialize_telecom_task(task_data)
        handler = route_by_task_type(task)
        # handler == "fault_management", "energy_efficiency", etc.
```

## 4. Event Subscription (Event-T)

### 4.1 Subscribing to Events

```python
from a2a_telecom.event_t import (
    EventSubscription, TelecomEventSubject, NotificationCondition,
    AssociatedObject, SubscriptionManager, serialize_event_subscription,
)
from a2a_telecom.extension import EVENT_T_NL_URI, set_extension_metadata

subscription = EventSubscription(
    subscription_instructions="Notify on critical RAN incidents in Dublin",
    event_subject=TelecomEventSubject.INCIDENT,
    notification_conditions=[
        NotificationCondition(
            parameter="severity",
            threshold=">= critical",
            description="Only critical and above",
        ),
    ],
    associated_objects=[
        AssociatedObject(
            identifier="DUB-RAN-*",
            object_type="cell_site",
            domain=NetworkDomain.RAN,
        ),
    ],
    reporting_format="application/json",
)

# Attach to A2A message
part = {"text": "Subscribe to Dublin RAN incidents"}
set_extension_metadata(part, EVENT_T_NL_URI, serialize_event_subscription(subscription))
```

### 4.2 Managing Subscriptions (Server Side)

```python
manager = SubscriptionManager()
sub_id = manager.create_subscription(subscription)  # Returns UUID
status = manager.get_subscription_status(sub_id)     # ACTIVE
manager.cancel_subscription(sub_id)                   # CANCELED
```

### 4.3 Sending Event Notifications

```python
from a2a_telecom.event_t import build_telecom_event, match_event, serialize_telecom_event

event = build_telecom_event(
    subject=TelecomEventSubject.INCIDENT,
    summary="Critical alarm on DUB-RAN-042",
    severity="critical",
    associated_objects=[
        AssociatedObject(identifier="DUB-RAN-042", object_type="cell_site"),
    ],
    subscription_id=sub_id,
)

# Check if event matches subscription conditions
if match_event(event, subscription.notification_conditions):
    event_data = serialize_telecom_event(event)
    # Send as A2A push notification or SSE event
```

## 5. Negotiation Patterns (Negotiation-T)

### 5.1 Multi-Round Negotiation Flow

```mermaid
sequenceDiagram
    participant R as Requester
    participant E as Executor
    R->>E: SendMessage (task + Negotiation-T)
    E->>R: Response (INPUT_REQUIRED + TargetNegotiation)
    R->>E: SendMessage (clarification)
    E->>R: Response (WORKING)
    E->>R: Response (COMPLETED + result)
```

### 5.2 Initiating Target Negotiation

```python
from a2a_telecom.negotiation_t import (
    Negotiation, NegotiationType, TargetNegotiation,
    NegotiationManager, serialize_negotiation,
)
from a2a_telecom.extension import NEGOTIATION_T_NL_URI, set_extension_metadata

neg = Negotiation(
    negotiation_type=NegotiationType.TARGET,
    target_negotiation=TargetNegotiation(
        objective_confirmation="Please confirm the diagnosis scope",
        original_objective="Diagnose fault on DUB-RAN-042",
        objective_recognition="Fault diagnosis on cell site DUB-RAN-042",
        follow_up_information="Should I also check neighboring sites?",
    ),
)

part = {"text": "Please clarify the scope of the fault diagnosis"}
set_extension_metadata(part, NEGOTIATION_T_NL_URI, serialize_negotiation(neg))
```

### 5.3 Managing Negotiation State (Server Side)

```python
manager = NegotiationManager()

# Start negotiation
session_id = manager.start_negotiation(NegotiationType.TARGET, neg)

# Process response from requester
response = Negotiation(
    negotiation_type=NegotiationType.TARGET,
    target_negotiation=TargetNegotiation(
        objective_confirmation="Confirmed: only DUB-RAN-042",
    ),
)
manager.process_negotiation_response(session_id, response)

# Complete when agreement is reached
manager.complete_negotiation(session_id)
```

### 5.4 Feasibility Negotiation

```python
from a2a_telecom.negotiation_t import FeasibilityNegotiation

feas = Negotiation(
    negotiation_type=NegotiationType.FEASIBILITY,
    feasibility_negotiation=FeasibilityNegotiation(
        feasibility_confirmation="Can you handle cross-domain diagnosis?",
        task_information="Fault spans RAN and transport domains",
        constraints="Must complete within 2 hours",
        output_format="Feasible/not-feasible with rationale",
    ),
)
```

### 5.5 Information Negotiation (with Rejection)

```python
from a2a_telecom.negotiation_t import InformationNegotiation

info = Negotiation(
    negotiation_type=NegotiationType.INFORMATION,
    information_negotiation=InformationNegotiation(
        information_supplement_request="Need transport topology data",
        required_information_items=["link capacities", "routing tables"],
        data_request_rejection="Cannot provide full routing tables",
        reason_for_rejection="Security policy restriction",
        alternative_solution_proposal="Can provide anonymized summary",
    ),
)
```

## 6. Working with Structured Prompts (IG1453A)

### 6.1 Loading and Rendering Templates

```python
from a2a_telecom.prompt import load_template, resolve_variables, render_to_markdown

# Load a template
prompt = load_template("templates/fault_diagnosis.yaml")

# Resolve variables
resolved = resolve_variables(prompt, {
    "Identifier": "INC-2026-001234",
    "Affected Objects": "DUB-RAN-042",
    "Fault Occurrence Time": "2026-04-02T10:15:00Z",
    "Related Information": "Alarm A1234, degraded RSRP",
})

# Render to markdown
markdown = render_to_markdown(resolved)
print(markdown)
# ## Role
# You are a fault diagnosis expert agent...
# ## Task Description
# Diagnose fault INC-2026-001234 affecting DUB-RAN-042...
```

### 6.2 Available Templates

| Template | Profile | Path |
|----------|---------|------|
| Basic ICT Task | Task-T | `templates/basic_template.yaml` |
| Fault Diagnosis | Task-T | `templates/fault_diagnosis.yaml` |
| Fault Repair | Task-T | `templates/fault_repair.yaml` |
| Complaint Handling | Task-T | `templates/complaint_handling.yaml` |
| Energy Optimization | Task-T | `templates/energy_optimization.yaml` |
| Performance Optimization | Task-T | `templates/performance_optimization.yaml` |
| Incident Events | Event-T | `templates/event_incident.yaml` |
| Energy Events | Event-T | `templates/event_energy.yaml` |
| Quality Events | Event-T | `templates/event_quality.yaml` |
| Target Negotiation | Negotiation-T | `templates/negotiation/target.yaml` |
| Feasibility Negotiation | Negotiation-T | `templates/negotiation/feasibility.yaml` |
| Information Negotiation | Negotiation-T | `templates/negotiation/information.yaml` |

## 7. Interaction Modes

A2A-T supports three interaction modes:

- **Natural Language (NL)**: Free-text task descriptions and responses
- **Structured (3GPP Intent)**: TS 28.312 intent payloads in `intent3gpp` field
- **Hybrid**: Natural language augmented with structured data

```python
# NL mode
task = TelecomTask(
    task_description="Diagnose fault on DUB-RAN-042",
    interaction_mode=InteractionMode.NATURAL_LANGUAGE,
)

# 3GPP Structured mode
task = TelecomTask(
    task_description="intent-based-optimization",
    interaction_mode=InteractionMode.STRUCTURED,
    intent_3gpp={"intentId": "INT-001", "intentType": "energySaving"},
)

# Hybrid mode
task = TelecomTask(
    task_description="Optimize energy on Dublin RAN cluster",
    interaction_mode=InteractionMode.HYBRID,
    intent_3gpp={"intentId": "INT-002", "targets": ["DUB-RAN-*"]},
)
```

## 8. Error Handling

```python
from a2a_telecom.task_t import TaskValidationError, validate_telecom_task

try:
    validate_telecom_task(TelecomTask())  # Missing task_description
except TaskValidationError as e:
    print(f"Validation error: {e}")
    # "task_description is mandatory for TelecomTask"
```
