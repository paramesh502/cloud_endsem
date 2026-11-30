#!/bin/bash
# deploy.sh — build image, load into kind, deploy to Kubernetes
# Run from review2/ directory: bash k8s/deploy.sh
set -e

export PATH="$HOME/bin:$PATH"
SCRIPT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$SCRIPT_DIR"

echo "=== FAS Kubernetes Deploy ==="

# 1. Check kind cluster exists
if ! ~/bin/kind get clusters 2>/dev/null | grep -q "^fas$"; then
  echo "ERROR: kind cluster 'fas' not found. Run: bash k8s/setup.sh"
  exit 1
fi
echo "✓ kind cluster 'fas' found"

# 2. Use correct Docker socket on macOS
if [ -S "$HOME/.docker/run/docker.sock" ]; then
  export DOCKER_HOST="unix://$HOME/.docker/run/docker.sock"
  echo "✓ Using Docker Desktop socket"
elif [ -S "/var/run/docker.sock" ]; then
  export DOCKER_HOST="unix:///var/run/docker.sock"
  echo "✓ Using default Docker socket"
else
  echo "ERROR: Docker daemon not running. Open Docker Desktop."
  exit 1
fi

# 3. Build image
echo "Building fas-app:latest ..."
docker build -t fas-app:latest .
echo "✓ Image built"

# 4. Load into kind
echo "Loading image into kind cluster (this takes ~1-2 min) ..."
~/bin/kind load docker-image fas-app:latest --name fas
echo "✓ Image loaded into cluster"

# 5. Apply manifests
echo "Deploying to Kubernetes ..."
kubectl apply -f k8s/deploy/
echo "✓ Manifests applied"

# 6. Wait for pod
echo "Waiting for pod to be Ready ..."
kubectl wait --for=condition=Ready pod -l app=fas-app -n fas --timeout=120s
echo "✓ Pod is Ready"

# 7. Status
echo ""
echo "=== Cluster Status ==="
kubectl get pods -n fas -o wide
kubectl get services -n fas
echo ""
echo "=== Access the app ==="
echo "Run:  kubectl port-forward svc/fas-app-service 5003:5003 -n fas"
echo "Then: http://127.0.0.1:5003"
