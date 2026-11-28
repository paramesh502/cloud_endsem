#!/usr/bin/env bash
# teardown.sh — Delete the FAS kind cluster.
# Run from the project root: bash k8s/teardown.sh
set -euo pipefail

KIND=${KIND_BIN:-$(command -v kind 2>/dev/null || echo "$HOME/bin/kind")}
CLUSTER_NAME=fas

if ! "$KIND" get clusters 2>/dev/null | grep -q "^${CLUSTER_NAME}$"; then
    echo "No cluster named '${CLUSTER_NAME}' found — nothing to delete."
    exit 0
fi

"$KIND" delete cluster --name "$CLUSTER_NAME"
echo "Cluster '${CLUSTER_NAME}' deleted."
