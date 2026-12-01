# Event-T Prompt Templates Reference

## Incident Events (`templates/event_incident.yaml`)

Subscribe to network fault/alarm events (IG1453A Section 4.3).

| Variable | Required | Description |
|----------|----------|-------------|
| `Monitored Objects` | Yes | Network elements to monitor |
| `Domain` | Yes | Network domain (RAN, TRANSPORT, CORE, IP) |
| `Severity Threshold` | Yes | Min severity (>= critical, >= major) |
| `Additional Conditions` | No | Extra trigger conditions |
| `Reporting Format` | No | Notification format |
| `Subscription Duration` | No | Subscription lifetime |
| `Auto Renew` | No | Auto-renew flag |

## Energy Events (`templates/event_energy.yaml`)

Subscribe to energy efficiency events (IG1453A Section 4.3).

| Variable | Required | Description |
|----------|----------|-------------|
| `Monitored Objects` | Yes | Cells/sites/regions to monitor |
| `Monitoring Scope` | No | Scope (site, cluster, region) |
| `Energy Threshold` | Yes | Consumption threshold |
| `Power State Changes` | No | Notify on state transitions |
| `Reporting Format` | No | Notification format |

## Quality Events (`templates/event_quality.yaml`)

Subscribe to QoS/QoE performance events (IG1453A Section 4.3).

| Variable | Required | Description |
|----------|----------|-------------|
| `Monitored Objects` | Yes | Elements/services to monitor |
| `Service Scope` | No | Service-level scope |
| `QoS Thresholds` | Yes | KPI thresholds (latency, throughput) |
| `SLA Violations` | No | SLA violation rules |
| `Escalation Conditions` | No | Auto-escalation conditions |
| `Reporting Format` | No | Notification format |
