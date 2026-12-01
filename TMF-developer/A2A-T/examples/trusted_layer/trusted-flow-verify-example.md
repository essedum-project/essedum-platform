# Trusted Flow Verify Example

This document shows how to call `identity/sign`, then verify the returned Trusted Flow proof with `identity/verify`.

## Sign Request

```bash
curl -X POST "https://stage-app.mef.dev/api/v2/fabric/identity/sign" \
  -H "Content-Type: application/json" \
  -d '{
    "agentFrom": "agent-a",
    "agentTo": "agent-b",
    "expiresInSeconds": 9000,
    "messageId": "msg-001",
    "contextId": "exec-12345",
    "taskId": "task-001",
    "process": {
      "processId": "Bts0447FaultResolution",
      "executionId": "exec-12345",
      "edgeId": "E_GW_SelectRepair_FiberReconnect",
      "pathId": "with-approvalDecision",
      "templateKey": "fiber_reconnect_execute",
      "templateVersion": "#latest"
    },
    "inputState": {
      "approvalDecision": "approved",
      "feasibilityFiber": {
        "decision": "yes",
        "confidence": 0.9
      },
      "feasibilityIP": {
        "decision": "no"
      },
      "feasibilityRAN": {
        "decision": "no"
      }
    },
    "securePassport": null,
    "text": "Execute fiber reconnect based on approved feasibility.",
    "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
      "structuredPrompt": {
        "interactionMode": "INTERACTION_MODE_NATURAL_LANGUAGE",
        "instructions": [
          {
            "content": "Execute fiber reconnect for site kiev-core-01 and incident INC-FIBER-999 based on approved feasibility.",
            "name": "Goal",
            "required": true,
            "variables": [
              {
                "name": "siteId",
                "value": "kiev-core-01"
              },
              {
                "name": "incidentId",
                "value": "INC-FIBER-999"
              }
            ]
          }
        ],
        "templateId": "fiber_reconnect_execute"
      },
      "targetType": "FiberService",
      "taskDescription": "Execute fiber reconnect based on approved feasibility."
    }
  }'
```

## Sign Response Shape

The response contains the three values required for verification:

```json
{
  "issuer": "https://stage-api.mef.dev/api/v2/fabric/identity",
  "keyId": "trusted-flow-signing-key-1",
  "detachedJws": "BASE64URL(protectedHeader)..BASE64URL(signature)",
  "securePassport": {
    "issuer": "https://stage-api.mef.dev/api/v2/fabric/identity",
    "subject": "agent-a",
    "audience": "agent-b",
    "passport_id": "PSP-...",
    "issued_at": 1779190667,
    "expires_at": 1779199667,
    "clientId": "agent-a",
    "sessionId": "ctx-...",
    "state": {
      "approvalDecision": "approved",
      "feasibilityFiber": {
        "decision": "yes",
        "confidence": 0.9
      },
      "feasibilityIP": {
        "decision": "no"
      },
      "feasibilityRAN": {
        "decision": "no"
      }
    },
    "signature": "BASE64URL_SIGNATURE",
    "signatureAlgorithm": "RS256",
    "keyId": "trusted-flow-signing-key-1"
  },
  "expiresAt": 1779199667,
  "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
    "structuredPrompt": {
      "profile": "task-t",
      "version": "1.0",
      "intent3gpp": null,
      "templateId": "fiber_reconnect_execute",
      "instructions": [
        {
          "name": "Goal",
          "content": "Execute fiber reconnect for site kiev-core-01 and incident INC-FIBER-999 based on approved feasibility.",
          "required": true,
          "variables": [
            {
              "name": "siteId",
              "value": "kiev-core-01",
              "description": "Site identifier"
            },
            {
              "name": "incidentId",
              "value": "INC-FIBER-999",
              "description": "Incident reference"
            }
          ]
        }
      ],
      "interactionMode": "INTERACTION_MODE_NATURAL_LANGUAGE"
    },
    "targetType": "FiberService",
    "taskDescription": "Execute fiber reconnect based on approved feasibility."
  }
}
```

## Verify Request

`identity/verify` must receive values from the same `identity/sign` response. Do not edit `securePassport`, `detachedJws`, or the canonical extension payload manually.

```bash
curl -X POST "https://stage-app.mef.dev/api/v2/fabric/identity/verify" \
  -H "Content-Type: application/json" \
  -d '{
    "detachedJws": "<sign.detachedJws>",
    "securePassport": {
      "...": "copy sign.securePassport exactly"
    },
    "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
      "...": "copy the canonical extension payload exactly"
    },
    "agentTo": "agent-b",
    "messageId": "msg-001",
    "contextId": "exec-12345",
    "taskId": "task-001"
  }'
```

A valid response:

```json
{
  "valid": true,
  "error": null,
  "message": null
}
```

## Curl Helper

This helper avoids manual copy/paste mistakes by taking the verification body directly from the sign response. It requires `jq`.

Create `sign-request.json`:

```json
{
  "agentFrom": "agent-a",
  "agentTo": "agent-b",
  "expiresInSeconds": 9000,
  "messageId": "msg-001",
  "contextId": "exec-12345",
  "taskId": "task-001",
  "process": {
    "processId": "Bts0447FaultResolution",
    "executionId": "exec-12345",
    "edgeId": "E_GW_SelectRepair_FiberReconnect",
    "pathId": "with-approvalDecision",
    "templateKey": "fiber_reconnect_execute",
    "templateVersion": "#latest"
  },
  "inputState": {
    "approvalDecision": "approved",
    "feasibilityFiber": { "decision": "yes", "confidence": 0.9 },
    "feasibilityIP": { "decision": "no" },
    "feasibilityRAN": { "decision": "no" }
  },
  "securePassport": null,
  "text": "Execute fiber reconnect based on approved feasibility.",
  "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
    "structuredPrompt": {
      "interactionMode": "INTERACTION_MODE_NATURAL_LANGUAGE",
      "instructions": [
        {
          "content": "Execute fiber reconnect for site kiev-core-01 and incident INC-FIBER-999 based on approved feasibility.",
          "name": "Goal",
          "required": true,
          "variables": [
            { "name": "siteId", "value": "kiev-core-01" },
            { "name": "incidentId", "value": "INC-FIBER-999" }
          ]
        }
      ],
      "templateId": "fiber_reconnect_execute"
    },
    "targetType": "FiberService",
    "taskDescription": "Execute fiber reconnect based on approved feasibility."
  }
}
```

Call `identity/sign` and save the response:

```bash
curl -sS -X POST "https://stage-app.mef.dev/api/v2/fabric/identity/sign" \
  -H "Content-Type: application/json" \
  --data-binary @sign-request.json \
  -o sign-response.json
```

Build the verify request from the same response:

```bash
EXTENSION_URL="https://github.com/a2a-t/extensions-telecom/task-t/nl/v1"

jq --arg extensionUrl "$EXTENSION_URL" '{
  detachedJws: .detachedJws,
  securePassport: .securePassport,
  agentTo: "agent-b",
  messageId: "msg-001",
  contextId: "exec-12345",
  taskId: "task-001"
} + {($extensionUrl): .[$extensionUrl]}' \
  sign-response.json > verify-request.json
```

Call `identity/verify`:

```bash
curl -sS -X POST "https://stage-app.mef.dev/api/v2/fabric/identity/verify" \
  -H "Content-Type: application/json" \
  --data-binary @verify-request.json
```

## How It Works

`identity/sign` issues a cryptographic proof that the platform allowed a specific Trusted Flow. `identity/verify` checks that this proof was not forged, was not changed, is not expired, has not already been used, and still matches the target agent, message, task, context, prompt, and trusted state.

The JWS signs this canonical payload:

```json
{
  "securePassport": {
    "...": "..."
  }
}
```

This is why verification needs both `detachedJws` and the exact same `securePassport`. The verifier reconstructs the canonical signed body from the submitted `securePassport`, base64url-encodes that canonical JSON, and verifies the JWS signature with the platform public key.

`securePassport` is the trusted evidence set. It says who initiated the flow, who the intended audience is, and which state claims passed policy checks. For example, Agent B can trust `approvalDecision = approved` and `feasibilityFiber.decision = yes` only because those values are inside the signed passport.

`detachedJws` is the platform signature. It proves that TrustedFlowSecurity signed the passport with the configured signing key.

The extension payload is required because the prompt payload is bound by hash. The JWS protected header contains `prh`, a hash of the canonical extension object. The verifier finds the dynamic URL extension field in the verify request, canonicalizes that object, hashes it, and compares it with `prh`. Use the canonical extension payload from the sign response because the signer may normalize or enrich the original extension object with fields such as `profile`, `version`, and variable `description`.

`agentTo`, `messageId`, `contextId`, and `taskId` are binding checks. They are compared with the protected header claims:

```json
{
  "aud": "agent-b",
  "msg": "msg-001",
  "tsk": "task-001",
  "ctx": "exec-12345"
}
```

This prevents a valid signature for one target, message, task, or context from being replayed against another call.

The protected header also contains `jti`, a unique token id. The verifier stores used `jti` values and rejects a second verification of the same JWS with `TRUSTED_FLOW_JTI_REUSED`. This is replay protection.

The complete flow is:

1. Agent A asks `identity/sign` to authorize a future call to Agent B.
2. TrustedFlowSecurity validates policy from `process`, `inputState`, and the extension metadata.
3. If policy allows the flow, it creates `securePassport`.
4. It computes the canonical extension hash and stores it in the JWS protected header as `prh`.
5. It signs canonical `{ "securePassport": ... }` and returns `detachedJws`, `securePassport`, and the canonical extension payload.
6. Agent A passes these values to Agent B or to `identity/verify`.
7. The verifier checks signature validity, passport integrity, prompt hash, issuer, subject, audience, message binding, expiry, and replay status.

Common failures:

| Error | Cause |
| --- | --- |
| `TRUSTED_FLOW_PROMPT_HASH_MISMATCH` | The dynamic URL extension payload does not match the canonical extension payload from the sign response. |
| `SECURE_PASSPORT_BINDING_MISMATCH` | `securePassport.issuer`, `subject`, or `audience` does not match JWS header claims. |
| `TRUSTED_FLOW_SIGNATURE_INVALID` | `securePassport` was changed, copied from another sign response, or contains altered whitespace inside string values such as `signature`. |
| `TRUSTED_FLOW_JTI_REUSED` | The same JWS was already verified once. Generate a new sign response. |
