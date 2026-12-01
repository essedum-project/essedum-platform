# auth_service

Minimal Python OAuth 2.0 Authorization Server — replaces the old
`oauth-java.service` (Spring Boot `Oauth2Server-0.0.1-SNAPSHOT.jar`).

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/oauth2/token` | Issue access token (`grant_type=client_credentials`) |
| `GET`  | `/oauth2/jwks`  | Public keys (resource servers verify JWTs with these) |
| `GET`  | `/.well-known/oauth-authorization-server` | Discovery metadata |
| `GET`  | `/healthz` | Liveness probe |

## Run

```bash
cd auth_service
pip install -r requirements.txt
python main.py
# Listens on :8084 by default
```

Override with env vars (all prefixed `AUTH_`):
- `AUTH_PORT` (default `8084`)
- `AUTH_ISSUER` (default `http://100.88.40.47:8084`) — set to public URL behind ALB
- `AUTH_CLIENT_ID` (default `isna-catalyst-client`)
- `AUTH_CLIENT_SECRET` (default `jmfSgtmhZokojgQ51VUd`)
- `AUTH_TOKEN_TTL` (default `3600`)
- `AUTH_KEY_PATH` (default `./auth_service_rsa.pem`) — RSA key persisted here

## Test

```bash
# Get a token
curl -X POST http://localhost:8084/oauth2/token \
  -u 'isna-catalyst-client:jmfSgtmhZokojgQ51VUd' \
  -d 'grant_type=client_credentials'

# Or via the ALB once deployed:
curl -X POST https://tmfdemo.idemo-ppc.com/oauth2/token \
  -u 'isna-catalyst-client:jmfSgtmhZokojgQ51VUd' \
  -d 'grant_type=client_credentials'

# Fetch the JWKs
curl http://localhost:8084/oauth2/jwks
```

The ALB already has rules for `/oauth2/*` and `/oauth2/token` pointing to
`TG-TMF-8084` — so this service is reachable from the public URL once
running on `100.88.40.47:8084`.

## Where it fits

```
GCP Adapter ─► POST /oauth2/token  ──► auth_service (this)  ──► JWT
GCP Adapter ─► POST /a2a/{kid}/... ──► agent_proxy  (validates JWT via /oauth2/jwks)
```
