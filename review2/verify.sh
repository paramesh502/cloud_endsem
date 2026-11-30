#!/bin/bash
# verify.sh — check all project components are running
# Usage: bash verify.sh

echo "=== FAS Project Health Check ==="

echo -n "1. Python app (port 5003): "
curl -sf http://127.0.0.1:5003/health > /dev/null 2>&1 && echo "OK" || echo "NOT RUNNING — run: python3 app.py"

echo -n "2. Prometheus (port 9090): "
curl -sf http://localhost:9090/-/healthy > /dev/null 2>&1 && echo "OK" || echo "NOT RUNNING — run: cd k8s/monitoring && docker compose up -d"

echo -n "3. Grafana (port 3000): "
curl -sf http://localhost:3000/api/health > /dev/null 2>&1 && echo "OK" || echo "NOT RUNNING — run: cd k8s/monitoring && docker compose up -d"

echo -n "4. Docker daemon: "
DOCKER_HOST=unix:///Users/$(whoami)/.docker/run/docker.sock docker info > /dev/null 2>&1 && echo "OK" || \
  docker info > /dev/null 2>&1 && echo "OK" || echo "NOT RUNNING — open Docker Desktop"

echo -n "5. kind binary: "
~/bin/kind version > /dev/null 2>&1 && echo "OK" || echo "NOT FOUND — it was installed at ~/bin/kind"

echo -n "6. kubectl: "
kubectl version --client > /dev/null 2>&1 && echo "OK" || echo "NOT FOUND"

echo -n "7. kind cluster 'fas': "
export PATH="$HOME/bin:$PATH"
~/bin/kind get clusters 2>/dev/null | grep -q "^fas$" && echo "OK (running)" || echo "NOT RUNNING — run: bash k8s/setup.sh"

echo -n "8. Tests: "
cd "$(dirname "$0")" && python3 -m pytest tests/ -q --tb=no 2>/dev/null | tail -1

echo ""
echo "=== URLs ==="
echo "Flask app:  http://127.0.0.1:5003"
echo "Prometheus: http://localhost:9090"
echo "Grafana:    http://localhost:3000  (admin/admin)"
echo ""
echo "=== Troubleshooting ==="
echo "Port in use:   lsof -ti:5003 | xargs kill"
echo "kind not found: export PATH=\"\$HOME/bin:\$PATH\""
echo "Docker context: docker context use desktop-linux"
