#!/usr/bin/env bash
# setup.sh — Create the 5-node kind cluster for FAS Kubernetes validation.
# Run from the project root: bash k8s/setup.sh
set -euo pipefail

KIND=${KIND_BIN:-$(command -v kind 2>/dev/null || echo "$HOME/bin/kind")}
KUBECTL=${KUBECTL_BIN:-$(command -v kubectl 2>/dev/null || echo "/Applications/Docker.app/Contents/Resources/bin/kubectl")}
CLUSTER_NAME=fas
CONFIG=k8s/kind-5node.yaml

# 1. Check Docker is running
if ! docker info >/dev/null 2>&1; then
    echo "ERROR: Docker daemon is not running."
    echo "       Start Docker Desktop, wait for the whale icon to become steady, then re-run this script."
    exit 1
fi

# 2. Check kind is available
if ! "$KIND" version >/dev/null 2>&1; then
    echo "ERROR: kind not found at '$KIND'."
    echo "       Install it: curl -Lo ~/bin/kind https://kind.sigs.k8s.io/dl/v0.23.0/kind-darwin-arm64 && chmod +x ~/bin/kind"
    echo "       Then add ~/bin to your PATH or set KIND_BIN=~/bin/kind before running this script."
    exit 1
fi

# 3. Create cluster (idempotent: skip if it already exists)
if "$KIND" get clusters 2>/dev/null | grep -q "^${CLUSTER_NAME}$"; then
    echo "Cluster '${CLUSTER_NAME}' already exists — skipping creation."
else
    echo "Creating kind cluster '${CLUSTER_NAME}' with config ${CONFIG} ..."
    "$KIND" create cluster --name "$CLUSTER_NAME" --config "$CONFIG"
fi

# 4. Verify all nodes are Ready
echo "Waiting for all nodes to be Ready (timeout 120 s) ..."
"$KUBECTL" wait --for=condition=Ready nodes --all --timeout=120s

echo ""
echo "SUCCESS: kind cluster '${CLUSTER_NAME}' is up and all nodes are Ready."
echo "Next steps:"
echo "  python run_experiments.py k8s5          # generate 120-pod plans"
echo "  python k8s/replay.py results/k8s5_plan_FAS_PMT.json --dry-run"
