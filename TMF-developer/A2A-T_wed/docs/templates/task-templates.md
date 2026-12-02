# Task-T Prompt Templates Reference

## Basic ICT Task (`templates/basic_template.yaml`)

Generic ICT task template with standard IG1453A sections.

| Variable | Required | Description |
|----------|----------|-------------|
| `Domain` | Yes | ICT domain (RAN, Transport, Core) |
| `Task Description` | Yes | Task requirements |
| `Event Time` | No | Triggering event timestamp |
| `Location` | No | Geographic/logical location |
| `Related Information` | No | Additional context |
| `Priority` | No | HIGH, MEDIUM, LOW |
| `Time Limit` | No | ISO 8601 duration |
| `Additional Constraints` | No | Other constraints |
| `Expected Output Format` | Yes | Output format description |

## Fault Diagnosis (`templates/fault_diagnosis.yaml`)

Root cause analysis for network faults (IG1453A Section 4.2).

| Variable | Required | Description |
|----------|----------|-------------|
| `Identifier` | Yes | Fault/incident ID |
| `Affected Objects` | Yes | Affected network elements |
| `Fault Occurrence Time` | Yes | Detection timestamp |
| `Related Information` | No | Alarms, logs, metrics |
| `Fault Context Objects` | No | Surrounding network context |
| `Priority` | No | Task priority |
| `Time Limit` | No | Max diagnosis time |
| `Domain Boundaries` | No | Domains to include/exclude |

**Example output:** Root cause with confidence score, impact assessment, repair recommendations.

## Fault Repair (`templates/fault_repair.yaml`)

Repair execution following diagnosis (IG1453A Section 4.2).

| Variable | Required | Description |
|----------|----------|-------------|
| `Identifier` | Yes | Fault/incident ID |
| `Affected Objects` | Yes | Affected network elements |
| `Fault Occurrence Time` | Yes | Detection timestamp |
| `Diagnosis Result` | Yes | Root cause from diagnosis |
| `Repair Actions` | Yes | Available repair procedures |
| `Rollback Plan` | Yes | Fallback if repair fails |
| `Approval Required` | Yes | Human approval needed (yes/no) |
| `Priority` | No | Task priority |
| `Maintenance Window` | No | Allowed repair time window |
| `Service Impact Tolerance` | No | Max acceptable disruption |

## Complaint Handling (`templates/complaint_handling.yaml`)

Customer complaint resolution (IG1453A Section 4.2).

| Variable | Required | Description |
|----------|----------|-------------|
| `Ticket Context` | Yes | Complaint ticket details |
| `Analysis Type` | Yes | Root cause, impact, SLA |
| `File Download Link` | No | Attachments/logs link |
| `Re-analyze` | No | Re-analysis flag |
| `SLA Deadline` | No | Resolution deadline |
| `Escalation Rules` | No | Escalation conditions |
| `Priority` | No | Task priority |

## Energy Optimization (`templates/energy_optimization.yaml`)

Network energy saving (IG1453A Section 4.2).

| Variable | Required | Description |
|----------|----------|-------------|
| `Intent Identifier` | Yes | Optimization intent ID |
| `Optimization Operation` | Yes | Specific operation (shutdown, sleep) |
| `Optimization Goals` | Yes | Target savings |
| `Optimization Context` | Yes | Traffic patterns, cell load |
| `Service Quality Floor` | No | Min acceptable quality |
| `Coverage Requirements` | No | Min coverage area |
| `Time Window` | No | Execution time period |

## Performance Optimization (`templates/performance_optimization.yaml`)

KPI improvement (IG1453A Section 4.2).

| Variable | Required | Description |
|----------|----------|-------------|
| `Performance Metrics` | Yes | KPIs to optimize |
| `Target Values` | Yes | Target thresholds |
| `Optimization Scope` | Yes | Network elements in scope |
| `Current Baseline` | Yes | Current measurements |
| `Priority` | No | Task priority |
| `Impact Tolerance` | No | Max service disruption |
| `Change Window` | No | Allowed change time |
