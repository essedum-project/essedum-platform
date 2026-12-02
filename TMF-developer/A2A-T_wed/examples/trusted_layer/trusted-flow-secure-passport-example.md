# Trusted Flow & Secure Passport End-to-End Example

This document provides a detailed end-to-end example of the interaction between two agents (Agent A and Agent B) utilizing the `TrustedFlowSecurity` platform to obtain and verify authorizations using **Pre-authorization Mode** and **State Contracts**.

## Phase 1: Generation (New Passport)

### Scenario
**Agent A** (Main Orchestrator) wants to send an A2A message to **Agent B** (Fiber Agent) to run a network repair. Because this is a security-sensitive operation with strict prerequisites, Agent B requires a **Platform-Attested Secure Passport** that proves the Orchestrator has gathered necessary approvals.

---

### Step 1: Agent A requests Pre-authorization from `identity/sign`

Agent A contacts `TrustedFlowSecurity` *before* constructing the final message. It provides the graph execution context (Process, Edge, Path), the intended template, and the gathered evidence (`inputState`). Note the flat structure.

**Request to `identity/sign`:**
```json
{
  "agentFrom": "main-orchestrator-agent",
  "agentTo": "fiber-agent",
  "expiresInSeconds": 900,
  
  "process": {
    "id": "Bts0447FaultResolution",
    "version": "1.0.0",
    "executionId": "exec-12345"
  },
  "edgeId": "E_GW_SelectRepair_FiberReconnect",
  "pathId": "with-approvalDecision",
  "templateKey": "fiber_reconnect_execute",
  "templateVersion": "#latest",
  
  "structuredPrompt": {
    "templateId": "fiber_reconnect_execute",
    "interactionMode": "INTERACTION_MODE_NATURAL_LANGUAGE",
    "instructions": [
      {
        "name": "Goal",
        "required": true,
        "content": "Execute fiber reconnect based on approved feasibility.",
        "variables": [
          { "name": "siteId", "value": "kiev-core-01" },
          { "name": "incidentId", "value": "INC-FIBER-999" }
        ]
      }
    ]
  },
  
  "inputState": {
    "approvalDecision": "approved",
    "feasibilityFiber": { "decision": "yes", "confidence": 0.9 },
    "feasibilityIP": { "decision": "no" },
    "feasibilityRAN": { "decision": "no" }
  },
  
  "securePassport": null
}
```

---

### Step 2 & 3: `identity/sign` validates State Contract and returns credentials

The platform evaluates the Catalyst 6-tuple policy and the State Contract:
1.  **6-Tuple Match:** Looks up the policy for `(main-orchestrator-agent, fiber-agent, E_GW_SelectRepair_FiberReconnect, fiber_reconnect_execute, #latest, with-approvalDecision)`.
2.  **Prompt Validation:** Verifies the provided `structuredPrompt` against the official registry template, compiles it, and generates an `intentHash`.
3.  **State Contract Validation:** The policy requires `["approvalDecision", "feasibilityFiber", "feasibilityIP", "feasibilityRAN"]`. The platform checks that `inputState` contains all these keys.
4.  **Guard Evaluation:** The platform executes any `Guard` expression (e.g., `$.feasibilityFiber.decision == 'yes'`).

If all checks pass, `TrustedFlowSecurity` generates:
1. **Secure Passport** encapsulating the validated `inputState`.
2. **Trusted Flow detached JWS** binding the passport, the 6-tuple context, and the `intentHash`.

**Response from `identity/sign`:**
```json
{
  "issuer": "https://stage-api.mef.dev/api/v2/auth/identity",
  "jwksUri": "https://stage-api.mef.dev/api/v2/auth/identity/.well-known/jwks.json",
  "algorithm": "RS256",
  "keyId": "trusted-flow-signing-key-1",
  "expiresAt": "2026-05-01T10:15:00+00:00",
  "detachedJws": "BASE64URL(protectedHeader)..BASE64URL(signature)",
  "protectedHeader": {
    "alg": "RS256",
    "typ": "JOSE",
    "kid": "trusted-flow-signing-key-1",
    "iss": "https://stage-api.mef.dev/api/v2/auth/identity",
    "sub": "main-orchestrator-agent",
    "aud": "fiber-agent",
    "sp": "fiber_reconnect_execute",
    "edg": "E_GW_SelectRepair_FiberReconnect",
    "pth": "with-approvalDecision",
    "inh": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "exp": 1777630500
  },
  "securePassport": {
    "issuer": "https://stage-api.mef.dev/api/v2/auth/identity",
    "subject": "main-orchestrator-agent",
    "audience": "fiber-agent",
    "passportId": "pass-998877",
    "state": {
      "approvalDecision": "approved",
      "feasibilityFiber": { "decision": "yes", "confidence": 0.9 },
      "feasibilityIP": { "decision": "no" },
      "feasibilityRAN": { "decision": "no" }
    }
  }
}
```

---

### Step 4: Agent A forwards A2A message to Agent B

Agent A constructs the final A2A message, attaching the JWS and the Secure Passport.

**HTTP Request from Agent A to Agent B:**
```http
POST /api/v2/agent/fiber-agent/message:send HTTP/1.1
Host: stage-api.mef.dev
Content-Type: application/json
Accept: application/json
A2A-Version: 1.0
A2A-Extensions: urn:agentmanagement:extensions:trusted-flow:v1
X-A2AT-JWS: BASE64URL(protectedHeader)..BASE64URL(signature)
```

```json
{
  "message": {
    "role": "ROLE_USER",
    "messageId": "msg-001",
    "contextId": "ctx-001",
    "taskId": "task-001",
    "extensions": [
      "urn:agentmanagement:extensions:trusted-flow:v1",
      "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1"
    ],
    "metadata": {
      "templateKey": "fiber_reconnect_execute",
      "templateVersion": "#latest",
      "edgeId": "E_GW_SelectRepair_FiberReconnect",
      "pathId": "with-approvalDecision",
      "urn:agentmanagement:extensions:secure-passport:v1": {
        "issuer": "https://stage-api.mef.dev/api/v2/auth/identity",
        "subject": "main-orchestrator-agent",
        "audience": "fiber-agent",
        "passportId": "pass-998877",
        "state": {
          "approvalDecision": "approved",
          "feasibilityFiber": { "decision": "yes", "confidence": 0.9 },
          "feasibilityIP": { "decision": "no" },
          "feasibilityRAN": { "decision": "no" }
        }
      }
    },
    "parts": [
      {
        "text": "Execute fiber reconnect based on approved feasibility.",
        "mediaType": "text/plain",
        "metadata": {
          "https://github.com/a2a-t/extensions-telecom/task-t/nl/v1": {
            "taskDescription": "Execute fiber reconnect based on approved feasibility.",
            "targetType": "Incident",
            "interactionMode": "INTERACTION_MODE_NATURAL_LANGUAGE",
            "structuredPrompt": {
              "templateId": "fiber_reconnect_execute",
              "interactionMode": "INTERACTION_MODE_NATURAL_LANGUAGE",
              "instructions": [
                {
                  "name": "Goal",
                  "required": true,
                  "content": "Execute fiber reconnect based on approved feasibility.",
                  "variables": [
                    { "name": "siteId", "value": "kiev-core-01" },
                    { "name": "incidentId", "value": "INC-FIBER-999" }
                  ]
                }
              ]
            }
          }
        }
      }
    ]
  }
}
```

---

### Step 5: Agent B verifies and executes

Upon receiving the request, Agent B (Fiber Agent) validates the platform's attestation:

1. **JWS Verification:** Verifies the detached JWS signature using the `TrustedFlowSecurity` public key.
2. **Binding:**
   - Ensures `sub` = `main-orchestrator-agent` and `aud` = `fiber-agent`.
   - Reconstructs the canonical body using the message properties (`templateKey`, `edgeId`, `pathId`, `securePassport`) and validates it against the JWS signature.
3. **Authorization:** Agent B trusts the `state`. It unpacks `feasibilityFiber` and `approvalDecision` to make its final local engineering decision, knowing securely that these facts were verified by the platform's Catalyst policy.

---

## Phase 2: Upgrade (Delta Merge & Tamper-Proofing)

### Scenario
The Orchestrator receives a successful execution report from the Fiber Agent (`fiberRepairResult`). Now, the Orchestrator needs to call the **Billing Agent** to finalize the billing for this incident. The Orchestrator presents its *existing* Secure Passport (proving the approvals were handled) alongside the *new* evidence (`fiberRepairResult`) as the Delta.

### Step 1: Orchestrator requests Delta Merge

The Orchestrator sends **BOTH** the existing `securePassport` and the new `inputState` to the Gateway.

**Request to `identity/sign`:**
```json
{
  "agentFrom": "main-orchestrator-agent",
  "agentTo": "billing-agent",
  "expiresInSeconds": 900,
  
  "process": {
    "id": "Bts0447FaultResolution",
    "version": "1.0.0",
    "executionId": "exec-12345"
  },
  "edgeId": "E_GW_Finalize_Billing",
  "pathId": "",
  "templateKey": "finalize_billing",
  "templateVersion": "#latest",
  
  "inputState": {
    "fiberRepairResult": { "status": "success", "materialsUsed": "15m" }
  },
  
  "securePassport": {
    "issuer": "https://stage-api.mef.dev/api/v2/auth/identity",
    "subject": "main-orchestrator-agent",
    "audience": "fiber-agent",
    "passportId": "pass-998877",
    "state": {
      "approvalDecision": "approved",
      "feasibilityFiber": { "decision": "yes", "confidence": 0.9 },
      "feasibilityIP": { "decision": "no" },
      "feasibilityRAN": { "decision": "no" }
    }
  }
}
```

### Step 2: Gateway merges and issues Upgraded Passport

The Gateway performs the following:
1. **Tamper Check:** Verifies the internal signature/integrity of the old `securePassport` (pass-998877).
2. **Delta Conflict Check:** Ensures `inputState` does not contain keys already present in the old passport (e.g., if `inputState` contained a tampered `"approvalDecision": "rejected"`, the Gateway would throw a `400 Bad Request`).
3. **Merge:** Safely merges the new `fiberRepairResult` into the existing `state`.
4. **Issue:** Generates a new JWS and an upgraded Secure Passport.

**Resulting Upgraded Passport (inside `identity/sign` response):**
```json
{
  "securePassport": {
    "issuer": "https://stage-api.mef.dev/api/v2/auth/identity",
    "subject": "main-orchestrator-agent",
    "audience": "billing-agent",
    "passportId": "pass-998878",
    "state": {
      "approvalDecision": "approved",
      "feasibilityFiber": { "decision": "yes", "confidence": 0.9 },
      "feasibilityIP": { "decision": "no" },
      "feasibilityRAN": { "decision": "no" },
      "fiberRepairResult": { "status": "success", "materialsUsed": "15m" }
    }
  }
}
```

The Orchestrator can now attach this *Upgraded Passport* to the A2A message for the Billing Agent, cryptographically proving that ALL steps (Approval, Feasibility, and Repair) were successfully completed and authorized.