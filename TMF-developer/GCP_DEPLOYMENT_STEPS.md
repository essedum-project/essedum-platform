# GCP Deployment & Test Steps — TMF/A2A-T Demo

End-to-end flow demonstrated:

```
caller (curl, mTLS)
   │
   ▼
server.py  (GCP VM, port 8000, mTLS in/out)         ← boyle/Fabric stub
   │
   ▼  https://35-241-11-120.nip.io/message:send  (mTLS via GCP HTTPS LB)
adapter-gcp  (Cloud Run service)                    ← signs & forwards to boyle
   │
   ▼  https://tmfdemo.idemo-ppc.com/a2a
agent.py  (AWS, port 8082)                          ← worker, returns SSE
```

---

## 0. Prerequisites on the GCP VM

VM: `instance-20260514-061459`, user `sparkervp`, working dir `~/TMF/`.

Required cert files (already present):
```
~/TMF/infosys.cert.pem      # Catalyst-issued Infosys leaf
~/TMF/infosys.key.pem       # Private key
~/TMF/ca-chain.cert.pem     # Intermediate + root concatenated
```

Required tooling:
```bash
sudo apt-get update
sudo apt-get install -y python3 python3-cryptography git curl jq
gcloud auth login        # if not already
gcloud config set project tmf-demo-496207
```

---

## 1. Deploy the adapter to Cloud Run

The adapter (`adapter-gcp/`) is a FastAPI service that:
- accepts unsigned `/register` from the agent
- JWS-signs the agent_card with the Infosys cert/key
- forwards to boyle Fabric over mTLS
- proxies `/message:send` requests to the agent (Pattern A response)

### 1a. Pull latest code
```bash
cd ~/TMF
git pull origin developer
```

### 1b. Confirm dependencies are wired
```bash
grep cryptography adapter-gcp/pyproject.toml
# Expect: "cryptography>=42.0",
```

### 1c. Deploy
```bash
cd ~/TMF/adapter-gcp
gcloud run deploy adapter-gcp --source . --region us-central1
```

Cloud Build runs `pip install .` from `pyproject.toml`, builds the image, then rolls a new revision.

### 1d. Verify startup
```bash
gcloud run services logs read adapter-gcp --region us-central1 --limit 20
```

Expect:
```
INFO app.lifespan: Loaded intermediate cert from /var/secrets/ca/value for JWS signing
INFO app.lifespan: Adapter ready (inbound_tls=False fabric=https://agent-fabric-api.boyle-rc.org agent=https://tmfdemo.idemo-ppc.com/a2a ...)
INFO:     Uvicorn running on http://0.0.0.0:8080
```

Adapter is reachable at:
- direct: `https://adapter-gcp-936770599855.us-central1.run.app`
- via LB (mTLS): `https://35-241-11-120.nip.io`

---

## 2. Register the agent (from AWS box)

Agent self-registers by POSTing its card to the adapter; adapter signs + forwards to boyle.

On AWS `100.88.40.47`:
```bash
cd ~/TMF/proxy_flow
nohup python3 agent.py > agent.log 2>&1 &

curl -s -X POST http://localhost:8082/register | jq
```

Expect:
```json
{
  "agent_id": "60be8ecb-f21a-4a01-bdd6-0e610e2e6c99",
  "kid": "infosys--demo-agent-11433c20",
  "operational_state": "AGENT_OPERATIONAL_STATE_ACTIVE",
  ...
}
```

If you get `409 Conflict`, the agent is already registered. To force a new registration, delete the old record from the GCP VM:
```bash
AGENT_ID="<existing agent_id>"
curl -X DELETE \
  --cert ~/TMF/infosys.cert.pem --key ~/TMF/infosys.key.pem \
  https://agent-fabric-api.boyle-rc.org/agents/${AGENT_ID}
```

### Verify in boyle
```bash
curl -s --cert ~/TMF/infosys.cert.pem --key ~/TMF/infosys.key.pem \
  https://agent-fabric-api.boyle-rc.org/agents \
  | jq '.[] | select(.kid | startswith("infosys")) | {agent_id, kid, name: .agent_card.name}'
```

---

## 3. Direct test through the LB → adapter → agent

```bash
LB_HOST="35-241-11-120.nip.io"

curl -v -X POST "https://${LB_HOST}/message:send" \
  --cert ~/TMF/infosys.cert.pem --key ~/TMF/infosys.key.pem \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "method": "message/send",
    "id": "test-mtls-1",
    "params": {
      "message": {
        "messageId": "msg-1",
        "parts": [{"text": "Test via LB with mTLS", "media_type": "text/plain"}]
      }
    }
  }'
```

Expect `HTTP/2 200`, `content-type: text/event-stream`, and four `event: status-update` blocks ending in `TASK_STATE_COMPLETED`.

---

## 4. Run the boyle/Fabric stub `server.py` on the GCP VM

This simulates a downstream caller-orchestrator hitting boyle, which then forwards to the adapter via the LB.

### 4a. Files needed in `~/TMF/proxy_flow/`
- `server.py`
- `jws.py`
- (optional) `openapi-server.yaml`

### 4b. Run
```bash
cd ~/TMF/proxy_flow
python3 server.py &
```

Expect:
```
[SERVER]  Listening on https://0.0.0.0:8000  (mTLS required)
[SERVER]  CERT=/home/sparkervp/TMF/infosys.cert.pem  KEY=/home/sparkervp/TMF/infosys.key.pem  CA=/home/sparkervp/TMF/ca-chain.cert.pem
[SERVER]  Forwarding /a2a/<kid>/message:send -> https://35-241-11-120.nip.io/message:send
```

Defaults are env-overridable:
```bash
TLS_CERT=...  TLS_KEY=...  CA_CHAIN=...  LB_BASE_URL=...  ADAPTER_PATH=...  SERVER_PORT=...
```

### 4c. Test via the stub
```bash
KID="infosys--demo-agent-11433c20"

curl -v --cert ~/TMF/infosys.cert.pem --key ~/TMF/infosys.key.pem \
  --cacert ~/TMF/ca-chain.cert.pem -k \
  -X POST "https://localhost:8000/a2a/${KID}/message:send" \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "method": "message/send",
    "id": "test-via-server-1",
    "params": {
      "message": {
        "messageId": "msg-1",
        "parts": [{"text": "Hello via server stub on GCP", "media_type": "text/plain"}]
      }
    }
  }'
```

Expect interleaved server log lines `[SERVER]  <- Adapter (stream) state=...` and the SSE event stream returned to curl, ending in `TASK_STATE_COMPLETED`.

---

## 5. Stop / cleanup

```bash
# Kill server.py
fg              # bring it to foreground, then Ctrl+C
# or
pkill -f "python3 server.py"

# Disable Cloud Run revision (does not delete it)
gcloud run services update-traffic adapter-gcp --region us-central1 --to-revisions=PREVIOUS=100
```

---

## Troubleshooting quick reference

| Symptom | Cause | Fix |
|---|---|---|
| `502 adapter unreachable: 409 Conflict` | Agent already registered | Delete via boyle DELETE, or bump `name`/`version` in agent.py |
| `ModuleNotFoundError: cryptography` (Cloud Run) | Forgot to add to `pyproject.toml` | `Dockerfile` installs from `pyproject.toml`, not `requirements.txt` |
| `ImportError: cannot import name 'verify_signed_card' from 'jws'` | Wrong `jws.py` on VM (adapter version copied) | Use `proxy_flow/jws.py` — has both sign + verify |
| `externally-managed-environment` from pip | Debian 12 PEP 668 | `sudo apt-get install python3-cryptography` |
| Container fails to start in Cloud Run | Build cached old layer; check logs | `gcloud run services logs read adapter-gcp --region us-central1` |
| `signature_invalid` from boyle | Card mutated after signing, or cert org mismatch | Ensure `agent_card.provider.organization == cert OrganizationName` |

---

## File locations summary

### On the GCP VM (`~/TMF/`)
- `infosys.cert.pem`, `infosys.key.pem`, `ca-chain.cert.pem` — Catalyst certs
- `adapter-gcp/` — Cloud Run source
- `proxy_flow/server.py`, `proxy_flow/jws.py` — boyle stub

### On the AWS VM (`~/TMF/proxy_flow/`)
- `agent.py` — worker agent listening on 0.0.0.0:8082
- `A2A-T/` (cloned) — for `a2a_telecom` Python imports

### Cloud Run
- Service: `adapter-gcp` in `tmf-demo-496207` / `us-central1`
- Secrets mounted at `/var/secrets/{cert,key,ca}/value`
- Env vars: `A2AT_AGENT_CALLBACK_URL=https://tmfdemo.idemo-ppc.com/a2a`

### GCP HTTPS LB
- Static IP: `35.241.11.120` → DNS `35-241-11-120.nip.io`
- mTLS policy: `adapter-gcp-mtls-policy` (REJECT_INVALID)
- TrustConfig: `fabric-ca-trust` (Catalyst root + intermediate)
- Server cert: Google managed (Trust Services WR3)
