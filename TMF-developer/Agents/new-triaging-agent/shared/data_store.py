"""Canned data store for the Contoso Manufacturing BIP-VIDEO-001 demo.

Every value mirrors the HVS2 scenario document so the agents narrate against
deterministic ground truth while the LLM is free to phrase the reasoning.
"""
from __future__ import annotations

# ----- Customer / service inventory (Phase A / B context) -----

CUSTOMERS = {
    "ENT-001": {
        "customerId": "ENT-001",
        "name": "Contoso Manufacturing Ltd",
        "accountTier": "Enterprise Platinum",
        "segment": "Manufacturing / Critical Infrastructure",
        "escalationSLA": {"resolutionHours": 4, "ackMinutes": 30},
        "services": ["BIP-VIDEO-001", "MPLS-VPN-ENT-001"],
    },
}

SERVICES = {
    "BIP-VIDEO-001": {
        "serviceId": "BIP-VIDEO-001",
        "serviceType": "Broadband IP Video (BIP) - real-time conferencing",
        "slaProfile": "SLA-BIP-VIDEO-PLAT",
        "customerId": "ENT-001",
    },
    "MPLS-VPN-ENT-001": {
        "serviceId": "MPLS-VPN-ENT-001",
        "serviceType": "MPLS L3VPN",
        "slaProfile": "SLA-VPN-PLAT",
        "customerId": "ENT-001",
    },
}

SLA_PROFILES = {
    "SLA-BIP-VIDEO-PLAT": {
        "profileId": "SLA-BIP-VIDEO-PLAT",
        "latencyMs": {"max": 80},
        "jitterMs": {"max": 5},
        "packetLossPct": {"max": 0.05},
        "mos": {"min": 3.5},
        "throughputMbps": {"min": 40},
        "sssrPct": {"min": 99.5},
        "availabilityPct": {"min": 99.95},
    }
}

# ----- KPI snapshots (Phase B) -----

KPI_SNAPSHOT_BEFORE = {
    "serviceId": "BIP-VIDEO-001",
    "windowEnd": "2026-05-06T09:00:00Z",
    "kpis": {
        "latencyMs": {"baseline": 22, "current": 145, "slaMax": 80,
                      "status": "BREACH", "deviationPct": 81},
        "jitterMs": {"baseline": 2, "current": 18, "slaMax": 5,
                     "status": "BREACH", "deviationPct": 260},
        "packetLossPct": {"baseline": 0.003, "current": 0.42, "slaMax": 0.05,
                          "status": "BREACH", "deviationPct": 740},
        "mos": {"baseline": 4.3, "current": 2.1, "slaMin": 3.5,
                "status": "BREACH", "deviationPct": -51},
        "throughputMbps": {"baseline": 48, "current": 31, "slaMin": 40,
                           "status": "BREACH", "deviationPct": -35},
        "sssrPct": {"baseline": 99.97, "current": 91.2, "slaMin": 99.5,
                    "status": "BREACH", "deviationPct": -8.8},
        "availabilityPct": {"baseline": 99.99, "current": 99.84, "slaMin": 99.95,
                            "status": "WARN", "deviationPct": -0.15},
    },
    "breachCount": 6,
    "totalKpis": 7,
}

KPI_SNAPSHOT_AFTER = {
    "serviceId": "BIP-VIDEO-001",
    "windowEnd": "2026-05-06T09:19:25Z",
    "kpis": {
        "latencyMs":      {"prefix": 145,   "current": 12,    "slaMax": 80,    "status": "WITHIN_SLA"},
        "jitterMs":       {"prefix": 18,    "current": 1.8,   "slaMax": 5,     "status": "WITHIN_SLA"},
        "packetLossPct":  {"prefix": 0.42,  "current": 0.004, "slaMax": 0.05,  "status": "WITHIN_SLA"},
        "mos":            {"prefix": 2.1,   "current": 4.2,   "slaMin": 3.5,   "status": "WITHIN_SLA"},
        "throughputMbps": {"prefix": 31,    "current": 47,    "slaMin": 40,    "status": "WITHIN_SLA"},
        "sssrPct":        {"prefix": 91.2,  "current": 99.96, "slaMin": 99.5,  "status": "WITHIN_SLA"},
        "availabilityPct":{"prefix": 99.84, "current": 99.99, "slaMin": 99.95, "status": "WITHIN_SLA"},
    },
    "allWithinSla": True,
}

# ----- Network topology / path (Phase B/C) -----

SERVICE_NETWORK_PATH = {
    "serviceId": "BIP-VIDEO-001",
    "path": [
        {"node": "CPE", "role": "Contoso MX gateway (site router)",
         "interface": "WAN uplink -> PE-CORE-03", "status": "UP/normal"},
        {"node": "PE-CORE-03", "role": "Provider Edge / MPLS PE (Cisco ASR 9001)",
         "interfaces": [
             {"name": "TenGigE0/0/0", "facing": "CPE-facing", "status": "UP/normal"},
             {"name": "TenGigE0/0/1", "facing": "backbone trunk", "status": "97.3% Tx SATURATED"},
             {"name": "TUN-BACKBONE-07", "facing": "MPLS TE", "status": "98% RSVP exceeded"},
         ]},
        {"node": "BACKBONE-TRK-07", "role": "IP backbone 10GE trunk segment",
         "interface": "TenGigE0/0/1",
         "status": "97.3% Tx / 62ms EF queue / 12,400 pps drops"},
        {"node": "CORE-01", "role": "Core backbone router (Juniper MX480)",
         "interface": "Aggregation towards far-end PE", "status": "UP/normal"},
        {"node": "ACCESS-14", "role": "Access aggregation (L3 uplink)",
         "interface": "Gi0/0/1 -> PE-CORE-03", "status": "UP/normal"},
    ],
    "backboneHint": "BACKBONE-TRK-07-segment",
    "alternatePath": {
        "trunk": "BACKBONE-TRK-11",
        "interface": "TenGigE0/1/0",
        "utilisationPct": 55,
        "headroomGbps": 4.5,
        "status": "DIVERSE-PATH-AVAILABLE",
    },
}

RESOLVED_NETWORK_PATH = {
    "segment": "BACKBONE-TRK-07-segment",
    "serviceId": "BIP-VIDEO-001",
    "hops": ["ACCESS-14", "PE-CORE-03", "BACKBONE-TRK-07 (TenGigE0/0/1)", "CORE-01"],
    "mplsTeTunnel": {
        "name": "TUN-BACKBONE-07",
        "signaling": "RSVP-TE",
        "reservedBwMbps": 1000,
    },
    "efClassMap": {
        "dscp": "EF (46)",
        "trafficClass": "video conferencing",
    },
}

REGIONAL_SCAN = {
    "segment": "BACKBONE-TRK-07-segment",
    "enterpriseCustomersImpacted": 7,
    "voiceCustomersImpacted": 3,
    "totalCustomers": 10,
    "kpiPatternMatch": "latency + loss + jitter elevated, session availability intact",
    "verdict": "network-layer fault (not CPE / service-specific)",
}

# ----- Telemetry / alarms (Phase C) -----

INTERFACE_TELEMETRY = {
    "node": "PE-CORE-03",
    "interface": "TenGigE0/0/1",
    "timestamp": "2026-05-06T09:00:00Z",
    "metrics": {
        "tx_util_pct": {"value": 97.3, "baseline": 52},
        "ef_queue_depth_ms": {"value": 62, "baseline": 4},
        "drop_rate_pps": {"value": 12400, "baseline": 0},
        "mpls_te_load_pct": {"value": 98, "baseline": 35,
                             "tunnel": "TUN-BACKBONE-07"},
        "ecmp_balance": {"value": "IMBALANCED", "baseline": "balanced"},
        "device_cpu_pct": {"value": 22, "baseline": 18},
    },
}

ACTIVE_ALARMS = [
    {
        "alarmId": "ALM-88412", "timestamp": "2026-05-06T08:52:00Z",
        "node": "PE-CORE-03", "interface": "TenGigE0/0/1",
        "message": "QoS: Interface utilisation exceeded 90% threshold - Tx 93.1%",
        "severity": "CRITICAL", "source": "gNMI", "kpiImpact": "Latency rising",
    },
    {
        "alarmId": "ALM-88418", "timestamp": "2026-05-06T08:53:00Z",
        "node": "PE-CORE-03", "interface": "TenGigE0/0/1 EF queue",
        "message": ("QoS: Output queue drops - 4,200 pps on EF+AF classes. "
                    "Video EF class directly impacted."),
        "severity": "CRITICAL", "source": "SYSLOG", "kpiImpact": "Packet loss +740%",
    },
    {
        "alarmId": "ALM-88423", "timestamp": "2026-05-06T08:58:00Z",
        "node": "PE-CORE-03", "interface": "TUN-BACKBONE-07",
        "message": ("MPLS-TE: Tunnel BW utilisation at 98% - exceeding RSVP "
                    "reservation. Auto-reroute evaluated, suppressed: no "
                    "alternate path with sufficient headroom at evaluation time."),
        "severity": "CRITICAL", "source": "SYSLOG", "kpiImpact": "RSVP exceeded",
    },
    {
        "alarmId": "ALM-88428", "timestamp": "2026-05-06T09:03:00Z",
        "node": "PE-CORE-03", "interface": "TUN-BACKBONE-07",
        "message": ("MPLS-TE: RSVP-TE re-optimisation suppressed - path "
                    "computation returned no feasible LSP with BW > 500Mbps. "
                    "Drops escalating to 12,400 pps."),
        "severity": "CRITICAL", "source": "SYSLOG", "kpiImpact": "No auto-recovery",
    },
]

# ----- RCA evidence (Phase D) -----

UTILISATION_TREND = {
    "node": "PE-CORE-03",
    "interface": "TenGigE0/0/1",
    "start": "2026-05-06T08:00:00Z",
    "end": "2026-05-06T09:05:00Z",
    "granularity": "5min",
    "samples": [
        {"t": "08:00Z", "tx_util_pct": 52, "ef_queue_ms": 4,  "drop_pps": 0},
        {"t": "08:20Z", "tx_util_pct": 63, "ef_queue_ms": 6,  "drop_pps": 0},
        {"t": "08:31Z", "tx_util_pct": 77, "ef_queue_ms": 14, "drop_pps": 180},
        {"t": "08:44Z", "tx_util_pct": 85, "ef_queue_ms": 28, "drop_pps": 1400},
        {"t": "08:52Z", "tx_util_pct": 93, "ef_queue_ms": 44, "drop_pps": 5800},
        {"t": "08:58Z", "tx_util_pct": 97, "ef_queue_ms": 58, "drop_pps": 10200},
        {"t": "09:00Z", "tx_util_pct": 97.3, "ef_queue_ms": 62, "drop_pps": 12400},
    ],
    "shape": "linear-ramp-40min",
    "verdict": "gradual surge - rules out micro-burst / DDoS hypothesis",
    "routingEvents": "no BGP / OSPF / IS-IS route-change events in window",
}

SYSLOG_TIMELINE = {
    "node": "PE-CORE-03",
    "facilities": ["QOS", "MPLS_TE", "RSVP", "IF_MGR", "PLATFORM"],
    "events": [
        {"ts": "2026-05-06T08:31:14Z", "sev": "WARN",
         "facility": "QOS",
         "message": ("%QOS-4-THRESHOLD: TenGigE0/0/1 Tx exceeded 75% - "
                     "class EF queuing delay rising")},
        {"ts": "2026-05-06T08:53:07Z", "sev": "CRIT",
         "facility": "QOS",
         "message": ("%QOS-3-OUTPUTDROP: TenGigE0/0/1 queue drops - "
                     "EF 3,800pps AF1 400pps")},
        {"ts": "2026-05-06T08:58:22Z", "sev": "CRIT",
         "facility": "MPLS_TE",
         "message": ("%MPLS_TE-3-BWEXCEED: Tunnel TUN-BACKBONE-07 BW 98% of "
                     "RSVP reservation 1,000,000kbps")},
        {"ts": "2026-05-06T09:03:11Z", "sev": "CRIT",
         "facility": "RSVP",
         "message": ("%RSVP-3-REOPTFAIL: TUN-BACKBONE-07 re-optimisation "
                     "suppressed - CSPF: no path found with BW >= 500,000kbps")},
    ],
    "absentFacilities": ["PLATFORM", "IF_MGR", "ENVMON"],
    "verdict": ("no hardware fault, no optics alarm, no FCS/CRC errors on "
                "TenGigE0/0/1 - rules out physical fault hypothesis"),
}

CMDB_CHANGES = {
    "node": "PE-CORE-03",
    "window": "last_24h",
    "approvedChanges": [],
    "emergencyChanges": [],
    "verdict": "zero approved or emergency changes - rules out config-change hypothesis",
}

QOS_POLICY = {
    "node": "PE-CORE-03",
    "interface": "TenGigE0/0/1",
    "direction": "output",
    "policyMap": "WAN-OUT-BIP-VIDEO",
    "classes": [
        {"name": "EF", "match": "dscp ef (46)",
         "priorityMbps": 200, "policeRateMbps": 250, "queueLimitMs": 10},
        {"name": "AF41", "match": "dscp af41",
         "bandwidthMbps": 400, "wred": "min 30ms max 60ms"},
        {"name": "class-default", "scheduler": "fair-queue",
         "bandwidth": "remaining"},
    ],
    "lastKnownGoodSnapshot": "2026-05-01",
    "matchesLastKnownGood": True,
    "verdict": ("policy unchanged vs last-known-good - rules out QoS "
                "mis-config hypothesis. Congestion is at physical interface "
                "scheduler, not within EF class queue."),
}

PLAYBOOK = {
    "playbookId": "MPLS-TE-CONGEST-REROUTE",
    "version": "v2.3",
    "rootCauseCode": "TMF-NET-IP-CONGESTION-001",
    "deviceType": "Cisco-IOS-XE-PE",
    "tunnelType": "RSVP-TE",
    "scope": ("Re-signal RSVP-TE tunnel to alternate explicit path via "
              "less-loaded trunk"),
    "changeAuthority": "CAB-2026-NET-007",
    "preApproved": True,
    "preApprovalCriteria": ("congestion-class IP backbone reroute, autonomous "
                            "execution permitted when affected tunnel load "
                            ">90% RSVP and alternate headroom >25%"),
    "rollback": "Re-signal back to original path; reversible in <30s",
    "blastRadius": ("SINGLE TUNNEL (traffic-affecting for <1s during re-signal "
                     "convergence)"),
    "riskScore": 0.18,
    "riskLabel": "LOW",
}

ALTERNATE_PATHS = {
    "tunnel": "TUN-BACKBONE-07",
    "candidates": [
        {
            "trunk": "BACKBONE-TRK-11",
            "interface": "TenGigE0/1/0",
            "node": "PE-CORE-03",
            "currentTxPct": 55,
            "headroomGbps": 4.5,
            "cspfPath": "PE-CORE-03 TenGigE0/1/0 -> P-CORE-06 -> CORE-01",
            "latencyDeltaMs": 2,
            "absoluteLatencyMs": 12,
            "maintenanceWindow": None,
            "pcepConfirmation": "BW available - confirmed via PCEP query to PCE-01",
            "selected": True,
        },
        {
            "trunk": "BACKBONE-TRK-09",
            "currentTxPct": 88,
            "selected": False,
            "rejectReason": "88% utilisation, insufficient headroom",
        },
    ],
}

# ----- Remediation (Phase D2) -----

PREFLIGHT = {
    "node": "PE-CORE-03",
    "alternatePath": "TenGigE0/1/0",
    "playbook": "MPLS-TE-CONGEST-REROUTE",
    "checks": [
        {"name": "Interface state (gNMI)",
         "result": "PASS",
         "detail": ("TenGigE0/1/0 oper-status=UP, Tx=56%, BFD to P-CORE-06=UP")},
        {"name": "NETCONF reachability",
         "result": "PASS",
         "detail": "SSH 10.0.1.3:830 - hello exchanged in 140ms"},
        {"name": "Maintenance window check",
         "result": "PASS",
         "detail": "no scheduled maintenance on TRK-11 in next 4 hours"},
        {"name": "Device config lock",
         "result": "PASS",
         "detail": "NETCONF <lock> on candidate datastore acquired (no competing sessions)"},
        {"name": "Current tunnel state",
         "result": "PASS",
         "detail": ("TUN-BACKBONE-07 admin-state=UP, oper-state=UP, "
                    "BW-in-use 980Mbps / 1000Mbps reserved, LSP active on "
                    "TenGigE0/0/1")},
    ],
    "overall": "PASS",
}

NETCONF_EDIT_CONFIG_RESULT = {
    "node": "PE-CORE-03",
    "datastore": "candidate",
    "operation": "edit-config",
    "configFragment": """<mpls xmlns=\"urn:ietf:params:xml:ns:yang:ietf-mpls\">
  <te-tunnels>
    <tunnel>
      <name>TUN-BACKBONE-07</name>
      <path-option>
        <preference>10</preference>
        <type>explicit</type>
        <explicit-path-name>EXPLICIT-PATH-TRK11</explicit-path-name>
      </path-option>
    </tunnel>
  </te-tunnels>
</mpls>
<explicit-path name=\"EXPLICIT-PATH-TRK11\">
  <index>1</index>
  <next-address>10.0.12.1</next-address>
</explicit-path>""",
    "validate": "PASS",
    "commitAt": "2026-05-06T09:17:12Z",
    "convergenceEvents": [
        {"ts": "09:17:14Z", "msg": "%MPLS_TE-5-RSVP_PATH: TUN-BACKBONE-07 PATH message sent via TenGigE0/1/0 to P-CORE-06"},
        {"ts": "09:17:16Z", "msg": "%MPLS_TE-5-RSVP_RESV: TUN-BACKBONE-07 RESV received - BW 1,000,000kbps reserved on TRK-11"},
        {"ts": "09:17:18Z", "msg": "%MPLS_TE-5-LSP_UP: TUN-BACKBONE-07 new LSP signalled UP on EXPLICIT-PATH-TRK11"},
        {"ts": "09:17:19Z", "msg": "%MPLS_TE-6-SWITCHOVER: TUN-BACKBONE-07 traffic switched to new LSP - old LSP teardown initiated"},
        {"ts": "09:17:21Z", "msg": "%MPLS_TE-6-LSP_TORN: TUN-BACKBONE-07 old LSP via TenGigE0/0/1 torn down"},
    ],
    "switchoverSeconds": 2,
    "makeBeforeBreak": True,
    "trk07TxAfter": 31,
    "trk11TxAfter": 74,
    "efQueueAfterMs": 3,
    "lockReleased": True,
    "changeRecord": {
        "changeId": "TRK07-REROUTE-20260506-001",
        "executedBy": "Remediation Agent (autonomous)",
        "authority": "CAB-2026-NET-007",
        "duration": "9 seconds",
        "rollbackAvailable": True,
    },
}

MAINTENANCE_WINDOWS = {
    "scope": "PE-CORE-03 / BACKBONE-TRK-11",
    "windowHours": 2,
    "windows": [],
    "verdict": "NONE",
}

CAPACITY_TICKET = {
    "ticketId": "TRK-CAP-2026-0142",
    "scope": "BACKBONE-TRK-07 committed capacity vs current 95th-percentile traffic",
    "raisedBy": "Remediation Agent",
}
