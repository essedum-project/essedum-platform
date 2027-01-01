#!/usr/bin/env bash
# =============================================================================
# Essedum Platform — Universal Kubernetes Deployment Script
# Zero hardcoded values — all config from docker/.env (copy of .env.sample).
# Works identically on AKS, 5G, and LFN clusters.
#
# Usage:
#   ./deploy.sh              — deploy / upgrade everything
#   ./deploy.sh status       — show rollout status of all workloads
#   ./deploy.sh validate     — validate env config without deploying
#   ./deploy.sh one-touch    — one command: build + push + deploy
#   ./deploy.sh one-touch frontend  — build only frontend images, then deploy
#
# Build cache control (passed through to build-and-push.sh):
#   BUILD_NO_CACHE=true ./deploy.sh one-touch all           — clean build of everything
#   BUILD_NO_CACHE_SERVICES="frontend-shell" ./deploy.sh one-touch all
#                                                           — cached build, except the
#                                                             listed services
#
# How environment-agnostic works:
#   1. Set ENVIRONMENT, KUBE_CONTEXT, KUBE_NAMESPACE, INGRESS_HOST, etc. in .env
#   2. Run ./deploy.sh — script handles context switching, namespace creation,
#      envsubst on all YAML, and rollout validation automatically.
# =============================================================================

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
ACTION="${1:-deploy}"
BUILD_TARGET="${2:-all}"

# ─── Colour helpers ──────────────────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; NC='\033[0m'
info()    { echo -e "${CYAN}[INFO]${NC}  $*"; }
success() { echo -e "${GREEN}[OK]${NC}    $*"; }
warn()    { echo -e "${YELLOW}[WARN]${NC}  $*"; }
error()   { echo -e "${RED}[ERROR]${NC} $*" >&2; exit 1; }
step()    { echo -e "\n${CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"; \
            echo -e "${CYAN}  $*${NC}"; \
            echo -e "${CYAN}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"; }

# ─── Load .env ───────────────────────────────────────────────────────────────
load_env() {
  local env_file=""
  for candidate in \
    "${REPO_ROOT}/.env" \
    "${REPO_ROOT}/docker/.env" \
    "${REPO_ROOT}/docker/.env.sample"; do
    if [[ -f "${candidate}" ]]; then
      env_file="${candidate}"
      break
    fi
  done

  [[ -z "${env_file}" ]] && \
    error "No .env file found. Copy docker/.env.sample → docker/.env and fill in your values."

  info "Loading config from: ${env_file}"
  local had_nounset=0
  [[ $- == *u* ]] && had_nounset=1
  set +u
  set -a
  # shellcheck disable=SC1090
  source "${env_file}"
  set +a
  (( had_nounset )) && set -u

  # Apply defaults for optional values
  KUBE_NAMESPACE="${KUBE_NAMESPACE:-aipns}"
  ENVIRONMENT="${ENVIRONMENT:-unknown}"
  VIBE_APPS_NAMESPACE="${VIBE_APPS_NAMESPACE:-vibe-apps}"
  VIBE_MCP_NAMESPACE="${VIBE_MCP_NAMESPACE:-vibe-mcp}"
  VIBE_AGENTS_NAMESPACE="${VIBE_AGENTS_NAMESPACE:-vibe-agents}"
  VIBE_PIPELINES_NAMESPACE="${VIBE_PIPELINES_NAMESPACE:-vibe-pipelines}"
  VIBE_TRAINING_NAMESPACE="${VIBE_TRAINING_NAMESPACE:-vibe-training}"
  INGRESS_CLASS="${INGRESS_CLASS:-nginx}"

  # Container-pipeline runtime wiring consumed by icip-service. These must be
  # absolute URLs — a blank value makes the deploy call fail with
  # "Target host is not specified".
  CONTAINER_PYJOB_URL="${CONTAINER_PYJOB_URL:-http://pyjob-executor-service.${KUBE_NAMESPACE}.svc.cluster.local:80}"
  CONTAINER_DEPLOYER_URL="${CONTAINER_DEPLOYER_URL:-http://adk-code-builder-deployer.${KUBE_NAMESPACE}.svc.cluster.local:5000}"
  CONTAINER_REGISTRY_PREFIX="${CONTAINER_REGISTRY_PREFIX:-${DOCKER_REGISTRY:-}/}"
  CONTAINER_TRAINING_EXECUTOR_URL="${CONTAINER_TRAINING_EXECUTOR_URL:-http://py-job-k8s-training-executer.${KUBE_NAMESPACE}.svc.cluster.local:5010}"
  # envsubst does not understand "${VAR:-default}", so defaults must be set here.
  ADK_DEPLOYER_IMAGE="${ADK_DEPLOYER_IMAGE:-adk-code-builder-deployer}"
  FRONTEND_ADMIN_CONSOLE_IMAGE="${FRONTEND_ADMIN_CONSOLE_IMAGE:-essedum-frontend-admin-console}"
  # K8s training executer (MTaaS). TRAIN_FETCHER_IMAGE is a full image reference.
  TRAINING_EXECUTOR_IMAGE="${TRAINING_EXECUTOR_IMAGE:-py-job-k8s-training-executer}"
  TRAINER_IMAGE="${TRAINER_IMAGE:-essedum-train}"
  TRAIN_FETCHER_IMAGE="${TRAIN_FETCHER_IMAGE:-${DOCKER_REGISTRY}/train-fetcher:${IMAGE_TAG}}"
  STORAGE_ENDPOINT_URL="${STORAGE_ENDPOINT_URL:-}"
  STORAGE_BUCKET="${STORAGE_BUCKET:-essedum-training}"
  STORAGE_REGION="${STORAGE_REGION:-us-east-1}"
  CLUSTER_NAME="${CLUSTER_NAME:-}"
  # Outbound host allow-list for data-service and icip-service. An empty value blocks the executor callbacks.
  SSRF_ALLOWED_HOSTS="${SSRF_ALLOWED_HOSTS:-pyjob-executor-service,langfuse-minio}"
  export VIBE_PIPELINES_NAMESPACE VIBE_TRAINING_NAMESPACE SSRF_ALLOWED_HOSTS \
    CONTAINER_PYJOB_URL CONTAINER_DEPLOYER_URL CONTAINER_REGISTRY_PREFIX CONTAINER_TRAINING_EXECUTOR_URL \
    ADK_DEPLOYER_IMAGE FRONTEND_ADMIN_CONSOLE_IMAGE \
    TRAINING_EXECUTOR_IMAGE TRAINER_IMAGE TRAIN_FETCHER_IMAGE \
    STORAGE_ENDPOINT_URL STORAGE_BUCKET STORAGE_REGION CLUSTER_NAME
}

# ─── Validate required variables ─────────────────────────────────────────────
validate_env() {
  step "Validating Configuration"
  local required=(
    DOCKER_REGISTRY IMAGE_TAG
    KUBE_NAMESPACE
    INGRESS_HOST TLS_SECRET_NAME
  )
  local missing=()

  for var in "${required[@]}"; do
    if [[ -z "${!var:-}" ]]; then
      missing+=("${var}")
      warn "  ✗ ${var} — NOT SET"
    else
      info "  ✓ ${var} = ${!var}"
    fi
  done

  if [[ -n "${KUBE_CONTEXT:-}" ]]; then
    info "  ✓ KUBE_CONTEXT = ${KUBE_CONTEXT}"
  else
    warn "  ! KUBE_CONTEXT not set — will use current kubeconfig context."
  fi

  [[ ${#missing[@]} -gt 0 ]] && \
    error "Missing required variables: ${missing[*]}. Edit docker/.env."

  success "Validation passed — Environment: ${ENVIRONMENT} | Namespace: ${KUBE_NAMESPACE}"
}

# ─── Apply with envsubst ──────────────────────────────────────────────────────
# envsubst replaces ${VAR} placeholders in YAML with values from the loaded env.
# This makes every YAML file fully environment-agnostic.
apply() {
  local label="$1"
  local file="$2"
  local full_path="${SCRIPT_DIR}/${file}"

  if [[ ! -f "${full_path}" ]]; then
    warn "[SKIP] Not found: ${file}"
    return
  fi

  info "Applying [${label}]  →  ${file}"
  envsubst < "${full_path}" | kubectl apply -f -
}

# ─── Wait for rollout ─────────────────────────────────────────────────────────
wait_for() {
  local name="$1"
  local ns="${2:-${KUBE_NAMESPACE}}"
  info "Waiting for deployment/${name} in ns/${ns} ..."
  if kubectl rollout status "deployment/${name}" -n "${ns}" --timeout=180s; then
    success "  deployment/${name} ready."
  else
    warn "  deployment/${name} timed out — check manually: kubectl describe pod -l app=${name} -n ${ns}"
  fi
}

# ─── Pre-flight checks ────────────────────────────────────────────────────────
check_prerequisites() {
  step "Pre-flight Checks"

  command -v kubectl    >/dev/null 2>&1 || error "kubectl not found in PATH."
  command -v envsubst   >/dev/null 2>&1 || \
    error "envsubst not found. Install: sudo apt-get install -y gettext-base"

  # Switch kubectl context dynamically — the core of environment-agnosticism
  if [[ -n "${KUBE_CONTEXT:-}" ]]; then
    info "Switching kubectl context → ${KUBE_CONTEXT}"
    kubectl config use-context "${KUBE_CONTEXT}" \
      || error "Cannot switch to context '${KUBE_CONTEXT}'. Run: kubectl config get-contexts"
  else
    local current_ctx
    current_ctx="$(kubectl config current-context 2>/dev/null || echo 'none')"
    warn "KUBE_CONTEXT not set — using current context: ${current_ctx}"
  fi

  # Override kubeconfig path if specified
  if [[ -n "${KUBE_CONFIG_PATH:-}" ]]; then
    export KUBECONFIG="${KUBE_CONFIG_PATH}"
    info "Using KUBECONFIG: ${KUBECONFIG}"
  fi

  # Shown as the cluster name in the MTaaS dashboard. `az aks get-credentials` names the kubeconfig cluster after the AKS resource.
  if [[ -z "${CLUSTER_NAME:-}" ]]; then
    CLUSTER_NAME="$(kubectl config view --minify -o jsonpath='{.clusters[0].name}' 2>/dev/null || true)"
    export CLUSTER_NAME
    info "CLUSTER_NAME not set — using kubeconfig cluster: ${CLUSTER_NAME:-<none>}"
  fi

  kubectl cluster-info >/dev/null 2>&1 \
    || error "Cannot reach Kubernetes cluster. Check kubeconfig / VPN / cluster status."

  success "Pre-flight OK — cluster is reachable."
}

# ─── DB SAFETY GUARD ─────────────────────────────────────────────────────────
# Verifies that PVCs already exist and are Bound before any MySQL/Qdrant deploy.
# Prevents accidentally creating a fresh empty volume on an existing cluster.
# Set DB_WIPE_PROTECTION=false in .env only for a brand-new cluster first install.
check_db_safety() {
  if [[ "${DB_WIPE_PROTECTION:-true}" == "false" ]]; then
    warn "DB_WIPE_PROTECTION=false — skipping PVC safety check (fresh install mode)."
    return 0
  fi

  local failed=0
  for pvc in "mysql-pvc" "qdrant-pvc"; do
    local phase
    phase="$(kubectl get pvc "${pvc}" -n "${KUBE_NAMESPACE}" \
      -o jsonpath='{.status.phase}' 2>/dev/null || echo "MISSING")"
    if [[ "${phase}" == "Bound" ]]; then
      success "  PVC ${pvc}: Bound ✓"
    else
      warn "  PVC ${pvc}: ${phase}"
      failed=1
    fi
  done

  if [[ "${failed}" -eq 1 ]]; then
    error "One or more database PVCs are not Bound. \
Run prerequisite steps first:
  kubectl apply -f aks-deployment/mysql_file_pv.yaml
  kubectl apply -f aks-deployment/qdrantfilepv.yaml
See aks-deployment/deploy-prerequisite.md for full instructions.
To skip this check for a fresh install: set DB_WIPE_PROTECTION=false in docker/.env"
  fi
}

# ─── DEPLOY ──────────────────────────────────────────────────────────────────
deploy() {
  step "Essedum Deployment — Env: ${ENVIRONMENT} | Cluster: ${KUBE_CONTEXT:-current} | Namespace: ${KUBE_NAMESPACE}"

  # ── [1/9] Ingress controller ─────────────────────────────────────────────
  info "--- [1/9] Ingress-NGINX controller ---"
  if [[ "${SKIP_INGRESS_NGINX_MANAGEMENT:-true}" == "true" ]]; then
    warn "Skipping ingress-nginx management (SKIP_INGRESS_NGINX_MANAGEMENT=true). Using existing ingress controller."
  else
    if ! apply "ingress-nginx" "ingress-nginx-deploy.yaml"; then
      warn "Ingress-NGINX apply failed (likely immutable admission Job on existing install). Continuing with existing ingress controller."
    fi
    wait_for "ingress-nginx-controller" "ingress-nginx"
  fi

  # ── [2/9] MetalLB (bare-metal / 5G / LFN; no-op on AKS) ─────────────────
  info "--- [2/9] MetalLB config ---"
  if [[ "${SKIP_METALLB:-false}" == "true" ]]; then
    warn "Skipping MetalLB config (SKIP_METALLB=true)."
  else
    apply "metallb-config" "metallib-config.yaml"
  fi

  # ── [3/9] Data stores ────────────────────────────────────────────────────
  info "--- [3/9] Data stores (MySQL, Qdrant) ---"
  check_db_safety
  apply "mysql"  "mysql_deployment_v3.yaml"
  apply "qdrant" "qdrant_deployment.yaml"
  wait_for "mysql"  "${KUBE_NAMESPACE}"
  wait_for "qdrant" "${KUBE_NAMESPACE}"

  # ── [4/9] Identity ───────────────────────────────────────────────────────
  info "--- [4/9] Keycloak ---"
  # Ensure the keycloak schema exists before Keycloak starts (it creates tables but not the DB)
  info "Ensuring 'keycloak' MySQL database exists ..."
  if kubectl rollout status deployment/mysql -n "${KUBE_NAMESPACE}" --timeout=30s >/dev/null 2>&1; then
    local mysql_pass
    mysql_pass="$(kubectl get secret essedum-db-secret -n "${KUBE_NAMESPACE}" \
      -o jsonpath='{.data.MYSQL_PASSWORD}' 2>/dev/null | base64 -d 2>/dev/null || echo "")"
    if [[ -n "${mysql_pass}" ]]; then
      kubectl exec -n "${KUBE_NAMESPACE}" deploy/mysql -- \
        mysql -u root -p"${mysql_pass}" \
        -e "CREATE DATABASE IF NOT EXISTS keycloak CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;" \
        2>/dev/null && success "  'keycloak' database ready." || warn "  Could not create keycloak DB — may already exist or secret missing."
    else
      warn "  essedum-db-secret not found — skipping keycloak DB pre-create."
    fi
  else
    warn "  MySQL not ready yet — skipping keycloak DB pre-create."
  fi
  apply "keycloak" "keycloak_deployment.yaml"
  wait_for "keycloak" "${KUBE_NAMESPACE}"

  # ── [5/9] Core application workloads ─────────────────────────────────────
  info "--- [5/9] Backend microservices ---"
  apply "essedum-backend-api-gateway"   "essedum-backend.yaml"
  apply "essedum-backend-usm"          "usm-service.yaml"
  apply "essedum-backend-icip"         "icip-service.yaml"
  apply "essedum-backend-data"         "data-service.yaml"
  apply "essedum-backend-vibe"         "vibe-service.yaml"

  wait_for "essedum-backend-api-gateway"  "${KUBE_NAMESPACE}"
  wait_for "essedum-backend-usm"         "${KUBE_NAMESPACE}"
  wait_for "essedum-backend-icip"        "${KUBE_NAMESPACE}"
  wait_for "essedum-backend-data"        "${KUBE_NAMESPACE}"
  wait_for "essedum-backend-vibe"        "${KUBE_NAMESPACE}"

  info "--- [5b/9] Frontend microservices (MFE shell + modules) ---"
  apply "mfe-manifest-configmap"              "essedum-mfe-manifest-configmap.yaml"
  apply "essedum-frontend-shell"              "essedum-frontend-shell.yaml"
  apply "essedum-frontend-agent"              "essedum-frontend-agent.yaml"
  apply "essedum-frontend-agent-designer"     "essedum-frontend-agent-designer.yaml"
  apply "essedum-frontend-data-ops"           "essedum-frontend-data-ops.yaml"
  apply "essedum-frontend-integration"        "essedum-frontend-integration.yaml"
  apply "essedum-frontend-vibe-studio"        "essedum-frontend-vibe-studio.yaml"
  apply "essedum-frontend-admin-console"      "essedum-frontend-admin-console.yaml"

  wait_for "essedum-frontend-shell"           "${KUBE_NAMESPACE}"
  wait_for "essedum-frontend-agent"           "${KUBE_NAMESPACE}"
  wait_for "essedum-frontend-agent-designer"  "${KUBE_NAMESPACE}"
  wait_for "essedum-frontend-data-ops"        "${KUBE_NAMESPACE}"
  wait_for "essedum-frontend-integration"     "${KUBE_NAMESPACE}"
  wait_for "essedum-frontend-vibe-studio"     "${KUBE_NAMESPACE}"
  wait_for "essedum-frontend-admin-console"   "${KUBE_NAMESPACE}"

  info "--- [5c/9] Supporting services ---"
  apply "pyjob-executor"     "pyjob-executor.yaml"
  apply "training-executor"  "pyjob-k8s-training-executor.yaml"
  apply "proxy"              "proxy-deployment.yml"
  apply "builder-rbac"       "builder-rbac.yml"
  apply "vibe-pipelines-ns"  "vibe-pipelines-namespace.yaml"
  apply "vibe-pipelines-rbac" "vibe-pipelines-rbac.yaml"
  apply "builder"            "builder-deployment.yml"
  apply "goosed"             "goosed-deployment.yaml"
  apply "goose-ui"           "goose-ui-deployment.yaml"
  apply "vibe-configmap"     "vibe-code-builder-configmap.yml"
  apply "vibe-builder"       "vibe-code-builder-deployment.yml"
  apply "agent-designer-backend" "agent-designer-backend.yaml"
  apply "vibe-pod-watcher-rbac"  "vibe-pod-watcher-rbac.yaml"
  apply "vibe-pod-watcher"       "vibe-pod-watcher-deployment.yaml"

  wait_for "pyjob-executor" "${KUBE_NAMESPACE}"
  wait_for "training-executer" "${KUBE_NAMESPACE}"
  wait_for "agent-designer-backend" "${KUBE_NAMESPACE}"
  wait_for "vibe-pod-watcher"       "${KUBE_NAMESPACE}"

  # ── [6/9] HPA ────────────────────────────────────────────────────────────
  info "--- [6/9] Horizontal Pod Autoscalers ---"
  apply "backend-hpa"  "essedum-backend-hpa.yaml"
  warn "Skipping monolithic manifest: essedum-ui-hpa.yaml (policy: microservices-only)."
  apply "keycloak-hpa" "keycloak-hpa.yaml"
  apply "pyjob-hpa"    "pyjob-executor-hpa.yaml"

  # ── [7/9] Ingress rules ───────────────────────────────────────────────────
  info "--- [7/9] Ingress rules (host: ${INGRESS_HOST}) ---"
  apply "frontend-ingress"        "essedum-frontend-ingress.yaml"
  apply "api-ingress"             "essedum-api-ingress.yaml"
  apply "keycloak-ingress"        "keycloak-ingress.yaml"
  apply "keycloak-proxy-ingress"  "keycloak-proxy-ingress.yaml"
  apply "main-ingress"            "ingress.yaml"
  apply "goose-ingress"        "goose-ingress.yaml"
  apply "vibe-builder-ingress" "vibe-code-builder-ingress.yaml"
  apply "vibe-pod-watcher-ingress" "vibe-pod-watcher-ingress.yaml"

  success "====== Deployment Complete ======"
  echo ""
  info "  Platform URL : https://${INGRESS_HOST}"
  info "  Keycloak URL : https://${INGRESS_HOST}/admin/master/console/"
  info "  Namespace    : ${KUBE_NAMESPACE}"
  info "  Environment  : ${ENVIRONMENT}"
  echo ""
  status
}

# ─── STATUS ──────────────────────────────────────────────────────────────────
status() {
  step "Deployment Status — Namespace: ${KUBE_NAMESPACE} | Env: ${ENVIRONMENT}"

  echo ""
  info "===== Workloads ====="
  kubectl get deployments,pods -n "${KUBE_NAMESPACE}" \
    -o wide --sort-by='.metadata.name' 2>/dev/null || true

  echo ""
  info "===== Services & Ingress ====="
  kubectl get services,ingress -n "${KUBE_NAMESPACE}" 2>/dev/null || true

  echo ""
  info "===== HPA ====="
  kubectl get hpa -n "${KUBE_NAMESPACE}" 2>/dev/null || true

  echo ""
  info "===== Ingress-NGINX controller ====="
  kubectl get pods,services -n ingress-nginx 2>/dev/null || true
}

# ─── TEARDOWN ────────────────────────────────────────────────────────────────
teardown() {
  error "Teardown is permanently disabled. No resources will be deleted by this script."
}

# ─── ONE-TOUCH (Build + Deploy) ─────────────────────────────────────────────
one_touch() {
  step "One-Touch Build + Deploy — Build target: ${BUILD_TARGET}"

  local preflight_script="${SCRIPT_DIR}/pre-flight-checks.sh"
  local backup_script="${SCRIPT_DIR}/backup-before-deploy.sh"
  local build_script="${SCRIPT_DIR}/build-and-push.sh"

  if [[ "${SKIP_ONE_TOUCH_PREFLIGHT:-false}" != "true" ]]; then
    if [[ -f "${preflight_script}" ]]; then
      info "Running pre-flight gate: ${preflight_script}"
      bash "${preflight_script}"
    else
      warn "Pre-flight script not found: ${preflight_script} (continuing)"
    fi
  else
    warn "Skipping pre-flight gate (SKIP_ONE_TOUCH_PREFLIGHT=true)."
  fi

  if [[ "${SKIP_ONE_TOUCH_BACKUP:-false}" != "true" ]]; then
    if [[ -f "${backup_script}" ]]; then
      info "Running backup capture: ${backup_script}"
      bash "${backup_script}"
    else
      warn "Backup script not found: ${backup_script} (continuing)"
    fi
  else
    warn "Skipping backup capture (SKIP_ONE_TOUCH_BACKUP=true)."
  fi

  [[ -f "${build_script}" ]] || error "Missing build script: ${build_script}"

  info "Running build stage via build-and-push.sh (${BUILD_TARGET})"
  bash "${build_script}" "${BUILD_TARGET}"

  success "Build stage complete. Starting deployment stage."
  deploy
}

# ─── Entry point ─────────────────────────────────────────────────────────────
step "Essedum Universal Deployment — Action: ${ACTION}"
load_env
validate_env
check_prerequisites

case "${ACTION}" in
  deploy)    deploy    ;;
  status)    status    ;;
  validate)  success "Config is valid for environment: ${ENVIRONMENT}." ;;
  one-touch|onetouch)
             one_touch ;;
  *) error "Unknown action '${ACTION}'. Valid: deploy | status | validate | one-touch" ;;
esac
