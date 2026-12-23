#!/usr/bin/env bash
# scripts/argocd-down.sh
# Idempotent teardown of ArgoCD and its Applications.
# Safe to re-run — each step is guarded against "already gone" errors.
#
# The Applications in infra/argocd/ carry no resources-finalizer, so deleting
# them leaves field-guide-api and launchpad running (they just stop being
# reconciled). Use `make undeploy` / `make undeploy-launchpad` to remove the apps.
#
# Usage:  bash scripts/argocd-down.sh
#         make argocd-down

set -o errexit

export MSYS_NO_PATHCONV=1   # suppress Git Bash POSIX-to-Windows path mangling

KCTX='--context=kind-kind'
NAMESPACE='argocd'
ARGOCD_VERSION='v3.6.7'     # keep in sync with scripts/argocd-up.sh
ARGOCD_MANIFEST="https://raw.githubusercontent.com/argoproj/argo-cd/${ARGOCD_VERSION}/manifests/install.yaml"
APP_NAMESPACE='default'
APPS='field-guide-api launchpad'

# ── Step 1: Delete the Applications ──────────────────────────────────────────
# Done first, while the CRD still exists. No finalizer → the workloads stay.
echo "==> Step 1: Deleting ArgoCD Applications..."
if kubectl ${KCTX} get crd applications.argoproj.io >/dev/null 2>&1; then
  for app in $APPS; do
    kubectl ${KCTX} delete -f "infra/argocd/${app}.yaml" --ignore-not-found --wait=false
  done
else
  echo "    Application CRD not found — skipping."
fi

# ── Step 2: Delete the ArgoCD install ────────────────────────────────────────
# Deleting by manifest also removes the cluster-scoped pieces that a namespace
# delete would leave behind (ClusterRoles, ClusterRoleBindings, argoproj.io CRDs).
# --wait=false: kubectl's own delete-wait is watch-based and can hang on
# Windows + Docker Desktop (docs/known-limitations.md); Step 3 polls instead.
echo "==> Step 2: Deleting ArgoCD ${ARGOCD_VERSION} install manifest..."
if kubectl ${KCTX} get namespace "${NAMESPACE}" >/dev/null 2>&1; then
  kubectl ${KCTX} delete -n "${NAMESPACE}" -f "${ARGOCD_MANIFEST}" --ignore-not-found --wait=false
else
  echo "    Namespace ${NAMESPACE} not found — skipping manifest delete."
fi

# ── Step 3: Delete the namespace (polling) ───────────────────────────────────
echo "==> Step 3: Deleting namespace ${NAMESPACE}..."
kubectl ${KCTX} delete namespace "${NAMESPACE}" --ignore-not-found --wait=false
DEADLINE=$(( $(date +%s) + 180 ))
while kubectl ${KCTX} get namespace "${NAMESPACE}" >/dev/null 2>&1; do
  if [ "$(date +%s)" -ge "$DEADLINE" ]; then
    echo "ERROR: namespace ${NAMESPACE} still terminating after 180s."
    echo "  ACTION: check 'kubectl ${KCTX} get namespace ${NAMESPACE} -o yaml' for stuck finalizers."
    exit 1
  fi
  sleep 5
done
echo "    Namespace deleted (or was already absent)."

# ── Step 4: Re-verify the apps are still healthy ─────────────────────────────
# Teardown must never take the apps down with it. Only smoke-test what is
# actually deployed.
echo "==> Step 4: Re-checking app health..."
if kubectl ${KCTX} -n "${APP_NAMESPACE}" get svc field-guide-api >/dev/null 2>&1; then
  make smoke
else
  echo "    field-guide-api not deployed — skipping smoke."
fi
if kubectl ${KCTX} -n "${APP_NAMESPACE}" get svc launchpad >/dev/null 2>&1; then
  make smoke-launchpad
else
  echo "    launchpad not deployed — skipping smoke-launchpad."
fi

echo "==> argocd-down complete."
