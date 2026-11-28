#!/usr/bin/env bash
# teardown.sh — Delete the FAS kind cluster.
# Run from the project root: bash k8s/teardown.sh
set -euo pipefail

KIND=${KIND_BIN:-$(command -v kind 2>/dev/null || echo "$HOME/bin/kind")}
CLUSTER_NAME=fas

"$KIND" delete cluster --name "$CLUSTER_NAME"
echo "Cluster '${CLUSTER_NAME}' deleted."
