#!/usr/bin/env bash
# adapter-gcp POC deployment for Cloud Shell.
# Idempotent: safe to re-run for releases (only the Cloud Run image rolls forward).
#
# Required env vars (export before running, or pass inline):
#   PROJECT      GCP project ID
#   DOMAIN       hostname the Fabric will call (e.g. adapter-poc.example.com)
#   AGENT_URL    agent callback URL (A2AT_AGENT_CALLBACK_URL)
#
# Optional overrides:
#   REGION              default: us-central1
#   REPO                default: adapter-gcp
#   SA                  default: adapter-gcp-sa
#   SVC                 default: adapter-gcp
#   FABRIC_BASE_URL     default: https://agent-fabric-api.boyle-rc.org
#   A2AT_REPO_PATH      default: $HOME/A2A-T
#   IMAGE_TAG           default: v<timestamp>
#   BEARER_TOKEN        agent bearer token (prompted if unset)
#
# Usage:
#   PROJECT=my-gcp-project DOMAIN=adapter.example.com AGENT_URL=https://agent.internal/inbound ./deploy.sh

set -euo pipefail

: "${PROJECT:?Set PROJECT to your GCP project ID}"
: "${DOMAIN:?Set DOMAIN to the hostname Fabric will call}"
: "${AGENT_URL:?Set AGENT_URL to the agent callback URL}"

REGION="${REGION:-us-central1}"
REPO="${REPO:-adapter-gcp}"
SA="${SA:-adapter-gcp-sa}"
SVC="${SVC:-adapter-gcp}"
FABRIC_BASE_URL="${FABRIC_BASE_URL:-https://agent-fabric-api.boyle-rc.org}"
A2AT_REPO_PATH="${A2AT_REPO_PATH:-$HOME/A2A-T}"
IMAGE_TAG="${IMAGE_TAG:-v$(date +%Y%m%d-%H%M)}"
CERT_DIR="./certs"

SA_EMAIL="${SA}@${PROJECT}.iam.gserviceaccount.com"
IMAGE="${REGION}-docker.pkg.dev/${PROJECT}/${REPO}/adapter-gcp:${IMAGE_TAG}"

log() { printf '\033[1;34m==> %s\033[0m\n' "$*"; }

# Prompt for bearer token if not set
if [[ -z "${BEARER_TOKEN:-}" ]]; then
  read -r -s -p "Agent bearer token (input hidden, press enter for empty): " BEARER_TOKEN
  echo
fi

log "Project: $PROJECT  Region: $REGION  Domain: $DOMAIN"
gcloud config set project "$PROJECT" >/dev/null

log "[1/12] Enabling APIs (idempotent)..."
gcloud services enable \
  run.googleapis.com compute.googleapis.com \
  certificatemanager.googleapis.com networksecurity.googleapis.com \
  artifactregistry.googleapis.com secretmanager.googleapis.com \
  cloudbuild.googleapis.com

log "[2/12] Extract cert bundle from $A2AT_REPO_PATH/certs/infosys.zip..."
mkdir -p "$CERT_DIR"

# Bundle layout (after extraction):
#   intermediate/certs/infosys.cert.pem        (client cert)
#   intermediate/private/infosys.key.pem       (private key)
#   intermediate/certs/intermediate.cert.pem   (intermediate CA)
#   root-ca/certs/ca.cert.pem                  (root CA)
# Some entries (.p12, .bundle.pem) are zip-encrypted; we skip them with -x.
# The other entries either aren't encrypted or use a blank password — we
# feed empty input to unzip's prompt with `printf '\n\n\n\n'` so it runs
# non-interactively, and tolerate any "skipping" warnings with `|| true`.

NEED_PEMS=(
  "intermediate/certs/infosys.cert.pem"
  "intermediate/private/infosys.key.pem"
  "intermediate/certs/intermediate.cert.pem"
  "root-ca/certs/ca.cert.pem"
)

# Skip extraction if all needed PEMs are already on disk
already_have=true
for f in "${NEED_PEMS[@]}"; do
  [[ -f "$CERT_DIR/$f" ]] || already_have=false
done

if $already_have; then
  log "  All required PEMs already present in $CERT_DIR — skipping unzip."
else
  printf '\n\n\n\n\n' | unzip -o "$A2AT_REPO_PATH/certs/infosys.zip" \
    -d "$CERT_DIR" \
    -x "intermediate/certs/infosys.p12" "intermediate/certs/infosys.bundle.pem" \
    >/dev/null 2>&1 || true
fi

# Verify
missing=()
for f in "${NEED_PEMS[@]}"; do
  [[ -f "$CERT_DIR/$f" ]] || missing+=("$f")
done
if (( ${#missing[@]} )); then
  echo "FATAL: missing PEMs in $CERT_DIR:" >&2
  printf '  %s\n' "${missing[@]}" >&2
  echo "Try a manual extract: " >&2
  echo "  unzip $A2AT_REPO_PATH/certs/infosys.zip -d $CERT_DIR" >&2
  echo "  (press Enter at each password prompt to skip encrypted entries)" >&2
  exit 1
fi

# Flatten to the names the rest of the script expects
cp "$CERT_DIR/intermediate/certs/infosys.cert.pem"      "$CERT_DIR/infosys.cert.pem"
cp "$CERT_DIR/intermediate/private/infosys.key.pem"     "$CERT_DIR/infosys.key.pem"
cat "$CERT_DIR/intermediate/certs/intermediate.cert.pem" \
    "$CERT_DIR/root-ca/certs/ca.cert.pem" \
    > "$CERT_DIR/infosys.ca-chain.pem"
chmod 600 "$CERT_DIR/infosys.key.pem"

ls -1 "$CERT_DIR"/*.pem | sed 's/^/    /'

log "[3/12] Artifact Registry repo..."
gcloud artifacts repositories describe "$REPO" --location="$REGION" >/dev/null 2>&1 \
  || gcloud artifacts repositories create "$REPO" \
       --repository-format=docker --location="$REGION"

log "[4/12] Service account $SA_EMAIL..."
gcloud iam service-accounts describe "$SA_EMAIL" >/dev/null 2>&1 \
  || gcloud iam service-accounts create "$SA"

upsert_secret_file() {
  local name="$1" path="$2"
  gcloud secrets describe "$name" >/dev/null 2>&1 \
    || gcloud secrets create "$name" --replication-policy=automatic >/dev/null
  gcloud secrets versions add "$name" --data-file="$path" >/dev/null
}
upsert_secret_str() {
  local name="$1" value="$2"
  gcloud secrets describe "$name" >/dev/null 2>&1 \
    || gcloud secrets create "$name" --replication-policy=automatic >/dev/null
  printf "%s" "$value" | gcloud secrets versions add "$name" --data-file=- >/dev/null
}

log "[5/12] Secret Manager: cert/key/CA/bearer..."
upsert_secret_file a2at-client-cert "$CERT_DIR/infosys.cert.pem"
upsert_secret_file a2at-client-key  "$CERT_DIR/infosys.key.pem"
upsert_secret_file a2at-ca-chain    "$CERT_DIR/infosys.ca-chain.pem"
if [[ -n "${BEARER_TOKEN}" ]]; then
  upsert_secret_str  a2at-agent-bearer-token "$BEARER_TOKEN"
else
  # Create the secret if missing, but do NOT add an empty version —
  # Secret Manager rejects empty payloads. If no version exists yet,
  # step 12 will skip mounting it into Cloud Run; the adapter handles
  # an absent A2AT_AGENT_BEARER_TOKEN by not attaching an Authorization
  # header (app/routes/fabric.py).
  gcloud secrets describe a2at-agent-bearer-token >/dev/null 2>&1 \
    || gcloud secrets create a2at-agent-bearer-token --replication-policy=automatic >/dev/null
  has_version=$(gcloud secrets versions list a2at-agent-bearer-token \
                  --limit=1 --format='value(name)' 2>/dev/null || true)
  if [[ -z "$has_version" ]]; then
    log "  Bearer token empty and no prior version — secret will NOT be mounted in Cloud Run."
    log "  Add a real token later with:"
    log "    printf '%%s' '<token>' | gcloud secrets versions add a2at-agent-bearer-token --data-file=-"
  else
    log "  Bearer token left unchanged (existing version $has_version preserved)."
  fi
fi

log "[6/12] Granting SA secret access (idempotent)..."
for s in a2at-client-cert a2at-client-key a2at-ca-chain a2at-agent-bearer-token; do
  gcloud secrets add-iam-policy-binding "$s" \
    --member="serviceAccount:$SA_EMAIL" \
    --role="roles/secretmanager.secretAccessor" --quiet >/dev/null
done

log "[7/12] Reserved static IP adapter-gcp-ip..."
gcloud compute addresses describe adapter-gcp-ip --global >/dev/null 2>&1 \
  || gcloud compute addresses create adapter-gcp-ip --global

log "[8/12] Managed SSL server cert for $DOMAIN..."
gcloud compute ssl-certificates describe adapter-gcp-server-cert --global >/dev/null 2>&1 \
  || gcloud compute ssl-certificates create adapter-gcp-server-cert \
       --global --domains="$DOMAIN"

log "[9/12] Cert Manager TrustConfig (Infosys + Fabric provider CAs)..."
# Google's TrustConfig wants ONE PEM cert per pemCertificate field.
# Inbound mTLS at the LB validates the CALLER's client cert against this trust
# store. We must therefore trust BOTH:
#   (a) our own Infosys CA chain  (so our own tests / other Infosys agents work)
#   (b) the Fabric provider's CA chain (Huawei/Boyle) (so Fabric -> Provider
#       relay calls land successfully when the Fabric pushes message:send to us)
#
# Fetch the Fabric CA chain over mTLS using our client cert. The Fabric exposes
# its full CA bundle at /ca/chain.pem under the same hostname (FABRIC_BASE_URL).
FABRIC_CA_PEM="$CERT_DIR/fabric-ca-chain.pem"
log "  Fetching Fabric CA chain from $FABRIC_BASE_URL/ca/chain.pem ..."
if curl -sS --fail --cert "$CERT_DIR/infosys.cert.pem" --key "$CERT_DIR/infosys.key.pem" \
    "$FABRIC_BASE_URL/ca/chain.pem" -o "$FABRIC_CA_PEM"; then
  log "  Saved Fabric CA chain to $FABRIC_CA_PEM"
else
  echo "WARNING: Could not fetch Fabric CA chain. Inbound Fabric->Provider mTLS" >&2
  echo "         calls will fail with client_cert_validation_failed at the LB." >&2
  echo "         Continuing with only the Infosys CA chain." >&2
  : > "$FABRIC_CA_PEM"
fi

# Split the Fabric CA bundle into individual certs. By convention the bundle
# is intermediate-first then root (RFC 5246 chain order); we feed both to the
# trust config (root -> trustAnchors, intermediate -> intermediateCas).
FABRIC_SPLIT_DIR="$CERT_DIR/fabric-ca-split"
rm -rf "$FABRIC_SPLIT_DIR" && mkdir -p "$FABRIC_SPLIT_DIR"
if [[ -s "$FABRIC_CA_PEM" ]]; then
  awk -v out="$FABRIC_SPLIT_DIR" '
    /-----BEGIN CERTIFICATE-----/ { i++; f = sprintf("%s/cert-%d.pem", out, i) }
    { print > f }
  ' "$FABRIC_CA_PEM"
fi
FABRIC_INT="$FABRIC_SPLIT_DIR/cert-1.pem"
FABRIC_ROOT="$FABRIC_SPLIT_DIR/cert-2.pem"

# Build the trust-config YAML. Always include the Infosys chain; conditionally
# include the Fabric chain when we successfully fetched it.
{
  echo 'name: fabric-ca-trust'
  echo 'trustStores:'
  echo '- trustAnchors:'
  echo '  - pemCertificate: |'
  sed 's/^/      /' "$CERT_DIR/root-ca/certs/ca.cert.pem"
  if [[ -s "$FABRIC_ROOT" ]]; then
    echo '  - pemCertificate: |'
    sed 's/^/      /' "$FABRIC_ROOT"
  fi
  echo '  intermediateCas:'
  echo '  - pemCertificate: |'
  sed 's/^/      /' "$CERT_DIR/intermediate/certs/intermediate.cert.pem"
  if [[ -s "$FABRIC_INT" ]]; then
    echo '  - pemCertificate: |'
    sed 's/^/      /' "$FABRIC_INT"
  fi
} > /tmp/trust-config.yaml

# `import` upserts (creates or updates)
gcloud certificate-manager trust-configs import fabric-ca-trust \
  --source=/tmp/trust-config.yaml --location=global

log "[10/12] ServerTLSPolicy (REJECT_INVALID)..."
if gcloud network-security server-tls-policies describe adapter-gcp-mtls-policy \
     --location=global >/dev/null 2>&1; then
  log "  ServerTLSPolicy already exists — skipping import (gcloud can't update once LB-bound)."
else
  cat > /tmp/server-tls-policy.yaml <<EOF
name: adapter-gcp-mtls-policy
mtlsPolicy:
  clientValidationMode: REJECT_INVALID
  clientValidationTrustConfig: projects/$PROJECT/locations/global/trustConfigs/fabric-ca-trust
EOF
  gcloud network-security server-tls-policies import adapter-gcp-mtls-policy \
    --source=/tmp/server-tls-policy.yaml --location=global
fi

log "[11/12] Build image $IMAGE..."
gcloud builds submit --tag "$IMAGE"

log "[12/12] Deploy Cloud Run service $SVC + LB plumbing..."

# Build the --set-secrets string. Always mount cert/key/CA; conditionally
# include the bearer token only if a real version exists.
SECRETS_STR="/var/secrets/cert/value=a2at-client-cert:latest"
SECRETS_STR+=",/var/secrets/key/value=a2at-client-key:latest"
SECRETS_STR+=",/var/secrets/ca/value=a2at-ca-chain:latest"
if gcloud secrets versions list a2at-agent-bearer-token --limit=1 \
     --format='value(name)' 2>/dev/null | grep -q .; then
  SECRETS_STR+=",A2AT_AGENT_BEARER_TOKEN=a2at-agent-bearer-token:latest"
  log "  Bearer token will be mounted from a2at-agent-bearer-token:latest"
else
  log "  Bearer token has no versions — A2AT_AGENT_BEARER_TOKEN env var will be unset"
fi

gcloud run deploy "$SVC" \
  --image "$IMAGE" \
  --region "$REGION" \
  --service-account "$SA_EMAIL" \
  --allow-unauthenticated \
  --ingress all \
  --cpu 1 --memory 512Mi --max-instances 3 \
  --set-env-vars "A2AT_FABRIC_BASE_URL=$FABRIC_BASE_URL,A2AT_INBOUND_TLS_ENABLED=false,A2AT_CLIENT_CERT=/var/secrets/cert/value,A2AT_CLIENT_KEY=/var/secrets/key/value,A2AT_CA_CHAIN=/var/secrets/ca/value,A2AT_AGENT_CALLBACK_URL=$AGENT_URL" \
  --set-secrets "$SECRETS_STR"

# Serverless NEG → Cloud Run
gcloud compute network-endpoint-groups describe adapter-gcp-neg --region="$REGION" >/dev/null 2>&1 \
  || gcloud compute network-endpoint-groups create adapter-gcp-neg \
       --region="$REGION" --network-endpoint-type=serverless --cloud-run-service="$SVC"

# Backend service
if ! gcloud compute backend-services describe adapter-gcp-backend --global >/dev/null 2>&1; then
  gcloud compute backend-services create adapter-gcp-backend \
    --global --load-balancing-scheme=EXTERNAL_MANAGED
  gcloud compute backend-services add-backend adapter-gcp-backend \
    --global --network-endpoint-group=adapter-gcp-neg \
    --network-endpoint-group-region="$REGION"
fi

# Always (re-)enable LB request logging at 100% sample rate. Required to
# diagnose inbound calls from the Fabric (see status, statusDetails fields
# such as client_cert_validation_failed). Idempotent — safe to re-run.
gcloud compute backend-services update adapter-gcp-backend --global \
  --enable-logging --logging-sample-rate=1.0 >/dev/null

# URL map
gcloud compute url-maps describe adapter-gcp-urlmap >/dev/null 2>&1 \
  || gcloud compute url-maps create adapter-gcp-urlmap \
       --default-service=adapter-gcp-backend

# Target HTTPS proxy
gcloud compute target-https-proxies describe adapter-gcp-proxy >/dev/null 2>&1 \
  || gcloud compute target-https-proxies create adapter-gcp-proxy \
       --url-map=adapter-gcp-urlmap \
       --ssl-certificates=adapter-gcp-server-cert \
       --server-tls-policy="projects/$PROJECT/locations/global/serverTlsPolicies/adapter-gcp-mtls-policy"

# Forwarding rule
gcloud compute forwarding-rules describe adapter-gcp-fr --global >/dev/null 2>&1 \
  || gcloud compute forwarding-rules create adapter-gcp-fr \
       --global --target-https-proxy=adapter-gcp-proxy \
       --ports=443 --address=adapter-gcp-ip

echo
log "Deployment complete."
echo
echo "Static IP (point DNS A record for $DOMAIN at this):"
gcloud compute addresses describe adapter-gcp-ip --global --format='value(address)'
echo
echo "Cloud Run native URL (agent → /register, /task/update):"
gcloud run services describe "$SVC" --region "$REGION" --format='value(status.url)'
echo
echo "Managed SSL cert status (must reach ACTIVE before Fabric can call /message:send):"
gcloud compute ssl-certificates describe adapter-gcp-server-cert --global \
  --format='value(managed.status,managed.domainStatus)'
echo
echo "Tail logs with:"
echo "  gcloud run services logs read $SVC --region $REGION --limit 50"
