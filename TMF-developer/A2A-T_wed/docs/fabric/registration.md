# Agent Registration Guide

## Overview

Agent registration in A2A-T Fabric involves two mandatory security layers:

1. **Mutual TLS (mTLS)** — the client presents a certificate issued by the
   Catalyst Intermediate CA to authenticate as a trusted provider.
2. **JWS AgentCardSignature** — the agent card payload is signed with the
   provider's private key; the Fabric verifies the signature against the
   configured provider trust bundle before accepting the registration.

```mermaid
sequenceDiagram
    participant P as Provider Agent
    participant F as Agent Fabric API
    participant CA as Provider Trust Bundle

    P->>F: TLS ClientHello + provider.cert.pem
    F->>CA: Verify client cert chain
    CA-->>F: Chain valid
    F-->>P: mTLS established

    P->>F: POST /agents<br/>{agent_card: {..., signatures: [JWS]},<br/> fabric_profile: {...}}
    F->>CA: Verify x5c chain in JWS protected header
    CA-->>F: Chain valid
    F->>F: Verify RS256 signature<br/>over canonical AgentCard payload
    F-->>P: 200 {agent_id, kid}
    F->>F: Write routing config to AgentGateway
```

## JWS AgentCardSignature

Every registration must include a `signatures` array in the agent card with at
least one JWS Flattened JSON Serialization entry (RFC 7515).

### Canonical Payload

The signed payload is the agent card serialized as compact JSON with sorted keys,
excluding the `signatures` field:

```python
import json

def canonical_card_payload(agent_card: dict) -> bytes:
    body = {k: v for k, v in agent_card.items() if k != "signatures"}
    return json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
```

### JWS Protected Header

```json
{
  "alg": "RS256",
  "kid": "<provider-organization-CN>",
  "x5c": ["<leaf-cert-standard-base64-DER>", "<intermediate-cert-standard-base64-DER>"]
}
```

- `x5c` values are **standard** (not URL-safe) base64 of DER-encoded certificates.
- `kid` is the leaf certificate's Common Name (the provider organization identifier).

### Signing

```python
import base64, json
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding as asym_padding
from cryptography.hazmat.primitives.serialization import Encoding


def b64std(cert) -> str:
    """Standard base64 of DER bytes (RFC 7515 §4.1.6 x5c)."""
    return base64.b64encode(cert.public_bytes(Encoding.DER)).decode("ascii")


def b64url(data: bytes) -> str:
    """URL-safe base64, no padding."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def build_provider_signature(agent_card: dict, key_path: str, cert_path: str,
                              intermediate_path: str) -> dict:
    with open(key_path, "rb") as f:
        private_key = serialization.load_pem_private_key(f.read(), password=None)
    with open(cert_path, "rb") as f:
        leaf = x509.load_pem_x509_certificate(f.read())
    with open(intermediate_path, "rb") as f:
        intermediate = x509.load_pem_x509_certificate(f.read())

    payload_bytes = canonical_card_payload(agent_card)

    protected = {"alg": "RS256", "kid": leaf.subject.get_attributes_for_oid(
        x509.NameOID.COMMON_NAME)[0].value,
        "x5c": [b64std(leaf), b64std(intermediate)]}
    protected_b64 = b64url(json.dumps(protected, sort_keys=True,
                                       separators=(",", ":")).encode("utf-8"))
    payload_b64 = b64url(payload_bytes)
    signing_input = f"{protected_b64}.{payload_b64}".encode("ascii")
    sig = private_key.sign(signing_input, asym_padding.PKCS1v15(), hashes.SHA256())

    return {"protected": protected_b64, "signature": b64url(sig)}
```

## Registration Request

```http
POST /agents HTTP/1.1
Host: agent-fabric-api.boyle-rc.org
Content-Type: application/json
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/fabric-t/registry/v1
```

```json
{
  "agent_card": {
    "name": "Wireless Agent",
    "description": "RAN domain fault management agent",
    "version": "1.0.0",
    "provider": {"organization": "Test-Provider-1", "url": "https://test-provider-1.example.com"},
    "capabilities": {"streaming": false},
    "defaultInputModes": ["text/plain"],
    "defaultOutputModes": ["text/plain"],
    "skills": [
      {
        "id": "fault-management",
        "name": "Fault Management",
        "description": "RAN domain fault detection and resolution",
        "tags": ["fault", "RAN", "diagnosis"]
      }
    ],
    "supportedInterfaces": [
      {
        "url": "https://my-agent-host:50001/a2a",
        "protocolBinding": "HTTP+JSON",
        "protocolVersion": "1.0"
      }
    ],
    "signatures": [
      {
        "protected": "<base64url-encoded JWS protected header>",
        "signature": "<base64url-encoded RS256 signature>"
      }
    ]
  },
  "fabric_profile": {
    "agentKind": "AGENT_KIND_UTILITY_BASED",
    "functionalScenario": "FUNCTIONAL_SCENARIO_FAULT_MANAGEMENT",
    "deployment": {
      "domain": "NETWORK_DOMAIN_RAN",
      "layer": "NETWORK_LAYER_NETWORK",
      "region": "Dublin",
      "url": "https://my-agent-host:50001/a2a"
    }
  }
}
```

### Response

```json
{
  "agent_id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "kid": "test-provider-1--wireless-agent-a1b2c3d4"
}
```

`kid` is the agent's canonical routing key, derived as
`<org-slug>--<name-slug>-<8hex>`. Use it for all subsequent API calls.

## Agent Discovery

```mermaid
sequenceDiagram
    participant C as Consumer Agent
    participant F as Agent Fabric API
    participant R as Registry

    C->>F: POST /agents:search<br/>{domain, functionalScenario}
    F->>R: Filter by domain + scenario
    R-->>F: Matching agent records
    F-->>C: [DiscoveredAgent, ...]
```

```http
POST /agents:search HTTP/1.1
Content-Type: application/json
```

```json
{
  "domain": "NETWORK_DOMAIN_TRANSPORT",
  "functionalScenario": "FUNCTIONAL_SCENARIO_SERVICE_PROVISIONING"
}
```

Response is a list of `DiscoveredAgent` objects, each containing `agent_id`,
`kid`, `agent_card`, and `fabric_profile`.

## Routing a Message

Once you have the target agent's `kid`, route a message through the Fabric:

```http
POST /a2a/{kid}/message:send HTTP/1.1
Content-Type: application/json
A2A-Extensions: https://github.com/a2a-t/extensions-telecom/task-t/nl/v1
X-Agent-Id: {sender-kid}
```

The Fabric resolves the `kid` to the agent's backing endpoint
(`supportedInterfaces[0].url`) and forwards the request via AgentGateway.

## Agent Status

```http
GET /agents/{kid}/status HTTP/1.1
```

```json
{"operational_state": "AGENT_OPERATIONAL_STATE_ACTIVE"}
```

## Deregistration

```http
DELETE /agents/{kid} HTTP/1.1
```

Returns `204 No Content` on success; `404` if the agent is already gone.

## Updating Agent Profile

```http
PUT /agents/{kid} HTTP/1.1
Content-Type: application/json
```

Send the same registration body with updated fields. The `kid` remains stable
across updates.

## Error Reference

| HTTP | Body | Cause |
|------|------|-------|
| 400 | `x5c_chain_invalid` | Provider cert chain not trusted by `AGENT_FABRIC_PROVIDER_TRUST_BUNDLE` |
| 400 | `signature_invalid` | RS256 signature does not verify over canonical payload |
| 409 | `agent_already_registered` | An active agent with the same name + provider already exists |
| 502 | `no backing endpoint` | AgentGateway has not yet propagated routing config (transient, retry) |
