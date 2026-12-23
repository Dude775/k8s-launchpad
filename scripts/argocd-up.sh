#!/usr/bin/env bash
# scripts/argocd-up.sh
# Idempotent install of ArgoCD (pinned) into its own `argocd` namespace on the
# kind cluster, a polling readiness check, then the two Applications in
# infra/argocd/ (field-guide-api, launchpad) that sync charts/<name> from main.
#
# Usage:  bash scripts/argocd-up.sh
#         make argocd-up

set -o errexit
# NOTE: set -o pipefail is intentionally omitted — it conflicts with the
# "|| true" idempotency guards used throughout this script (mirrors cluster-setup.sh).

export MSYS_NO_PATHCONV=1   # suppress Git Bash POSIX-to-Windows path mangling

KCTX='--context=kind-kind'
NAMESPACE='argocd'
ARGOCD_VERSION='v3.6.7'
ARGOCD_MANIFEST="https://raw.githubusercontent.com/argoproj/argo-cd/${ARGOCD_VERSION}/manifests/install.yaml"
APP_NAMESPACE='default'     # same namespace the Makefile's deploy targets use
APPS='field-guide-api launchpad'

# ── Prerequisite gate ────────────────────────────────────────────────────────
for tool in docker kubectl; do
  command -v "$tool" >/dev/null 2>&1 || {
    echo "ERROR: $tool is not installed or not on PATH."
    exit 1
  }
done
docker info >/dev/null 2>&1 || {
  echo "ERROR: Docker daemon is not running."
  exit 1
}
kubectl ${KCTX} get nodes >/dev/null 2>&1 || {
  echo "ERROR: kind cluster (context kind-kind) is not reachable."
  echo "  ACTION: run 'make cluster-up' first."
  exit 1
}

# ── Step 1: Namespace ────────────────────────────────────────────────────────
echo "==> Step 1: Ensuring namespace ${NAMESPACE} exists..."
if kubectl ${KCTX} get namespace "${NAMESPACE}" >/dev/null 2>&1; then
  echo "    Namespace already exists — skipping."
else
  kubectl ${KCTX} create namespace "${NAMESPACE}"
fi

# ── Step 2: Install ArgoCD (pinned) ──────────────────────────────────────────
# --server-side: the ApplicationSet CRD is bigger than the 262KB annotation limit
# of client-side apply. --force-conflicts makes re-runs / upgrades idempotent.
# Both are what the upstream ArgoCD getting-started guide uses.
echo "==> Step 2: Applying ArgoCD ${ARGOCD_VERSION} install manifest..."
kubectl ${KCTX} apply -n "${NAMESPACE}" --server-side --force-conflicts -f "${ARGOCD_MANIFEST}"

# ── Step 3: Readiness (polling) ──────────────────────────────────────────────
# Polling `kubectl get` on a deadline — NOT `kubectl wait` / `helm --wait`.
# Watch-based waits hang on Windows + Docker Desktop + kind (see
# docs/known-limitations.md). First install pulls ~5 images, so allow 300s.
echo "==> Step 3: Waiting for ArgoCD workloads to become Ready (polling, 300s)..."
READY_DEADLINE=$(( $(date +%s) + 300 ))
while true; do
  # One line per workload: "<kind/name> <desired> <ready>". A missing
  # readyReplicas renders as empty, so the awk check treats it as not ready.
  WORKLOADS=$(kubectl ${KCTX} get deployments,statefulsets -n "${NAMESPACE}" \
    -o jsonpath='{range .items[*]}{.kind}/{.metadata.name}{" "}{.spec.replicas}{" "}{.status.readyReplicas}{"\n"}{end}' 2>/dev/null || true)
  TOTAL=$(echo "$WORKLOADS" | grep -c . || true)
  NOT_READY=$(echo "$WORKLOADS" | awk 'NF && $2 != $3 { print $1 }' || true)
  if [ "$TOTAL" -gt 0 ] && [ -z "$NOT_READY" ]; then
    echo "    All ${TOTAL} ArgoCD workload(s) Ready."
    break
  fi
  if [ "$(date +%s)" -ge "$READY_DEADLINE" ]; then
    echo "ERROR: ArgoCD workloads not Ready within 300s:"
    echo "$NOT_READY" | sed 's/^/    /'
    kubectl ${KCTX} get pods -n "${NAMESPACE}" -o wide
    exit 1
  fi
  sleep 5
done

# ── Step 4: How to reach the UI ──────────────────────────────────────────────
echo "==> Step 4: ArgoCD UI access (port-forward only, no Ingress/NodePort):"
echo "    UI:       kubectl port-forward -n ${NAMESPACE} svc/argocd-server 8443:443"
echo "              then open https://localhost:8443 (self-signed cert — accept the warning)"
echo "    Login:    admin"
echo "    Password: kubectl -n ${NAMESPACE} get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d; echo"

# ── Step 5: Apply the Applications ───────────────────────────────────────────
echo "==> Step 5: Applying ArgoCD Applications..."
if ! kubectl ${KCTX} get crd applications.argoproj.io >/dev/null 2>&1; then
  echo "ERROR: CRD applications.argoproj.io not found — the install in Step 2 did not complete."
  exit 1
fi
for app in $APPS; do
  kubectl ${KCTX} apply -f "infra/argocd/${app}.yaml"
done

# ── Step 6: Sync self-check (D-03 pattern from observability-up.sh) ──────────
# Only apps that were already deployed with `make up-all` are checked — their
# images are in the local registry, so Synced/Healthy is expected. An app that
# isn't deployed yet still gets synced by ArgoCD, but would sit in
# ImagePullBackOff until its image is built and pushed.
echo "==> Step 6: Checking Application sync/health..."
for app in $APPS; do
  if ! kubectl ${KCTX} -n "${APP_NAMESPACE}" get svc "$app" >/dev/null 2>&1; then
    echo "    WARNING: '${app}' was not deployed before ArgoCD — skipping its check."
    echo "    ArgoCD will create it; make sure the image exists (make up-all, or the app's build + load targets)."
    continue
  fi
  DEADLINE=$(( $(date +%s) + 180 ))
  echo "    Waiting for ${app} to be Synced + Healthy..."
  while true; do
    STATE=$(kubectl ${KCTX} get application "$app" -n "${NAMESPACE}" \
      -o jsonpath='{.status.sync.status} {.status.health.status}' 2>/dev/null || true)
    if [ "$STATE" = "Synced Healthy" ]; then
      echo "      PASS  ${app} → ${STATE}"
      break
    fi
    if [ "$(date +%s)" -ge "$DEADLINE" ]; then
      echo "ERROR: ${app} not Synced + Healthy within 180s (last state: '${STATE}')."
      kubectl ${KCTX} get application "$app" -n "${NAMESPACE}" \
        -o jsonpath='{range .status.conditions[*]}{.type}{": "}{.message}{"\n"}{end}' 2>/dev/null || true
      echo "  ACTION: open the ArgoCD UI (Step 4 above) and check the app's sync errors."
      exit 1
    fi
    sleep 5
  done
done

kubectl ${KCTX} get applications -n "${NAMESPACE}"
echo "==> argocd-up complete."
