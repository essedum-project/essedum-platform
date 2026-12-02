# proxy_flow — Catalyst-cert variant (mTLS + streaming + JWS)

Three-party A2A-T demo: **Server ↔ Adapter ↔ Agent**, with mTLS on the Server↔Adapter leg, SSE streaming for updates, and JWS-signed Agent Cards on registration.

**This variant points at the real Catalyst cert bundles** in [../A2A-T/certs/infosys/](../A2A-T/certs/infosys/) rather than self-signed locals. For the self-signed working snapshot see [../proxy_flow_mtls_self_signed/](../proxy_flow_mtls_self_signed/); for the no-mTLS reference see [../proxy_flow-plainhttp/](../proxy_flow-plainhttp/).

## Layout

| | Component | Listener | Transport |
|---|---|---|---|
| Server | [server.py](server.py) | `:8000` | HTTPS + mTLS |
| Adapter north | [adapter.py](adapter.py) | `:8501` | HTTPS + mTLS |
| Adapter south | [adapter.py](adapter.py) | `:8500` | HTTP |
| Agent | [agent.py](agent.py) | `:9001` | HTTP |

## Certificate setup

All three roles share the **Infosys provider identity** from the Catalyst bundle:

| Role | Cert file |
|---|---|
| Server cert | `A2A-T/certs/infosys/intermediate/certs/infosys.cert.pem` |
| Server key | `A2A-T/certs/infosys/intermediate/private/infosys.key.pem` |
| Adapter cert | same Infosys cert/key |
| Adapter key | same Infosys cert/key |
| Trust anchor | `A2A-T/certs/infosys/intermediate/certs/intermediate.cert.pem` (Huawei Catalyst Intermediate CA) |

In production each party would carry its own provider cert (Infosys, Infovista, Amdocs, etc.) all issued by the same Catalyst CA. The demo uses one identity for all three slots for simplicity.

### Caveats with using these certs locally

The Catalyst-issued certs were minted specifically for clients connecting to `agent-fabric.boyle-rc.org`:

- `extendedKeyUsage = clientAuth` only — no `serverAuth` EKU
- Subject `CN=infosys`, no Subject Alternative Name

Python's `ssl` module is lenient enough to accept the cert as a server identity in practice. The demo also keeps `check_hostname = False` on every client context, so the missing SAN doesn't bite. Both relaxations are present in [server.py](server.py) and [adapter.py](adapter.py) and would be reversed against the real Fabric.

## Files

| File | Role |
|---|---|
| [server.py](server.py) | Agent Fabric stub; mTLS listener; JWS verifier; SSE pipe |
| [adapter.py](adapter.py) | Middleman; URL-swap; JWS signer; mTLS north + HTTP south |
| [agent.py](agent.py) | Worker; Part classifier (text / data / raw / url); SSE emitter |
| [jws.py](jws.py) | JWS sign + verify helpers (RS256, RFC 7515 Flattened JSON) |
| [REGISTRATION_AND_DELEGATION.md](REGISTRATION_AND_DELEGATION.md) | Step-by-step walkthrough of both flows |
| [A2A-T Proxy Flow.postman_collection.json](A2A-T%20Proxy%20Flow.postman_collection.json) | 4-request Postman collection |

There is **no** `generate_certs.py` here and **no** local `certs/` folder — all cert material comes from the A2A-T bundle.

## Run

```powershell
cd d:\TMF\proxy_flow
# three terminals:
python server.py
python adapter.py
python agent.py
```

## Postman one-time setup

Open Postman → **Settings → Certificates → Add Certificate**:

| Field | Value |
|---|---|
| Host | `localhost:8000` |
| PFX file | `d:\TMF\A2A-T\certs\infosys\intermediate\certs\infosys.p12` |
| Passphrase | *(blank — the bundle is not password-protected)* |

Or instead use the individual PEM files:

| Field | Value |
|---|---|
| CRT file | `d:\TMF\A2A-T\certs\infosys\intermediate\certs\infosys.cert.pem` |
| KEY file | `d:\TMF\A2A-T\certs\infosys\intermediate\private\infosys.key.pem` |

On each delegate request: **Settings tab → SSL certificate verification: OFF** (the Catalyst CA isn't installed in Postman's trust store and the cert has no SAN for `localhost`).

## Two Postman calls drive the demo

1. `POST http://localhost:9001/register` — Agent registers via Adapter (plain HTTP), Adapter forwards over mTLS to Server, Adapter JWS-signs the card before forwarding, Server verifies JWS.
2. `POST https://localhost:8000/a2a/{{kid}}/message:send` — Server forwards delegate over mTLS through Adapter (mTLS) to Agent (HTTP); a 4-event SSE stream returns through the chain.

Part-type variants 2a/2b/2c demonstrate plain text, structured JSON, and mixed payloads.

## OpenAPI specs

Each component documents its own endpoints in an OpenAPI 3.0 file and serves it live:

| Component | Spec file | Live URL |
|---|---|---|
| Server | [openapi-server.yaml](openapi-server.yaml) | `https://localhost:8000/openapi.yaml` (needs mTLS) |
| Adapter | [openapi-adapter.yaml](openapi-adapter.yaml) | `http://localhost:8500/openapi.yaml` (south) or `https://localhost:8501/openapi.yaml` (north, mTLS) |
| Agent | [openapi-agent.yaml](openapi-agent.yaml) | `http://localhost:9001/openapi.yaml` |

Three easy ways to browse them:

1. **Swagger Editor** (no install) — open [editor.swagger.io](https://editor.swagger.io/), File → Import file, pick one of the `openapi-*.yaml` files. You get an interactive view of every endpoint, schema, and example.
2. **Postman** — File → Import → drag the YAML in. Postman generates a collection from the spec.
3. **Curl** — `curl http://localhost:9001/openapi.yaml` (or via Postman with mTLS for the HTTPS ones).

## Switching between variants

| Want to… | Use folder |
|---|---|
| Run with self-signed certs (clean room, no Catalyst dependency) | [../proxy_flow_mtls_self_signed/](../proxy_flow_mtls_self_signed/) |
| Run without any TLS (debug the protocol independently) | [../proxy_flow-plainhttp/](../proxy_flow-plainhttp/) |
| Run with Catalyst-issued certs (this folder) | here |

Code is identical across variants except for:
- cert path constants (top of `server.py` / `adapter.py`)
- absence/presence of `generate_certs.py`
- the cert files themselves
- HTTPS vs HTTP in URLs

If you eventually want to point at the real Fabric at `agent-fabric-api.boyle-rc.org` you'd also need to:
- Set `check_hostname = True` on client contexts
- Remove the local Server entirely (the real Fabric is the Server)
- Build a `ca-chain.cert.pem` covering the full intermediate→root path
