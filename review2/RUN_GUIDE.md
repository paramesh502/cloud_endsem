# FAS Project Run Guide

This guide covers every way to run the Fault-Aware Scheduling (FAS) project on macOS Apple Silicon (arm64).

## Prerequisites

- macOS with Apple Silicon (arm64)
- Docker Desktop installed and running
- Python 3.11+ with pip
- kubectl installed
- kind at ~/bin/kind (already installed at v0.23.0)

## Quick start (3 commands)

```bash
cd /Users/paramesh502/Documents/cloud_endsem_clean/review2
pip install -r requirements.txt
python app.py   # → http://127.0.0.1:5003
```

**Expected output:**
```
 * Running on http://127.0.0.1:5003
 * Running on http://0.0.0.0:5003
```

Open http://127.0.0.1:5003 in your browser. You should see the FAS dashboard or a JSON response.
Verify the health endpoint: `curl http://127.0.0.1:5003/health` → `{"port": 5003, "status": "ok"}`

## Run experiments

```bash
python run_experiments.py main --seeds 1 2 3
# Results saved to results/ (synthetic) or results_real/ (with --trace-dir)
python plot_results.py   # generates charts
```

**Expected output:** Experiment logs printed to stdout, result JSON/CSV files written to results/.

## Docker build and run

```bash
# Build
docker build -t fas-app:latest .
# Run
docker run -p 5003:5003 fas-app:latest
# Access: http://127.0.0.1:5003
```

**Expected output:**
```
Successfully built <image_id>
Successfully tagged fas-app:latest
 * Running on http://0.0.0.0:5003
```

## Prometheus + Grafana (local monitoring, no cluster needed)

```bash
# Start Docker Desktop first, then:
cd k8s/monitoring
docker compose up -d
# Prometheus: http://localhost:9090
# Grafana:    http://localhost:3000  (admin/admin)
# To stop: docker compose down
```

**Expected output:** Container names printed with status `Started`.

### Grafana setup
1. Open http://localhost:3000 and log in with admin/admin.
2. Go to **Connections → Data sources → Add data source → Prometheus**.
3. Set URL to `http://fas-prometheus:9090`.
4. Click **Save & test** — you should see "Data source is working".
5. Go to **Dashboards → New → Import**.
6. Click **Upload JSON file** and select `k8s/monitoring/grafana-dashboard.json`.
7. Click **Import**.

## Kubernetes with kind (local cluster)

```bash
# Prerequisites: Docker Desktop running
export PATH="$HOME/bin:$PATH"   # adds kind to PATH

# Create 5-node cluster
bash k8s/setup.sh

# Build image into kind cluster (no registry needed)
docker build -t fas-app:latest .
~/bin/kind load docker-image fas-app:latest --name fas

# Deploy
kubectl apply -f k8s/deploy/

# Check status
kubectl get pods -n fas
kubectl get services -n fas

# Access the app (kind NodePort via port-forward)
kubectl port-forward svc/fas-app-service 5003:5003 -n fas
# → http://127.0.0.1:5003

# Tear down
bash k8s/teardown.sh
```

**Expected output:**
```
# After kubectl apply:
namespace/fas created
deployment.apps/fas-app created
service/fas-app-service created

# After kubectl get pods -n fas (once running):
NAME                       READY   STATUS    RESTARTS   AGE
fas-app-xxxxxxxxx-xxxxx    1/1     Running   0          30s

# After port-forward:
Forwarding from 127.0.0.1:5003 -> 5003
```

## Verify everything is running

```bash
bash verify.sh
```

**Expected output:**
```
=== FAS Project Health Check ===
1. Python app (port 5003): OK
2. Prometheus (port 9090): OK
3. Grafana (port 3000): OK
4. Docker daemon: OK
5. kind binary: OK
6. kubectl: OK
7. Tests: 34 passed, 13 skipped in X.XXs

=== URLs ===
Flask app:  http://127.0.0.1:5003
Prometheus: http://localhost:9090
Grafana:    http://localhost:3000  (admin/admin)
```

## Troubleshooting

- **Port 5000/5001/5002 in use:** macOS AirPlay uses these — the app runs on 5003.
- **`kind: command not found`:** run `export PATH="$HOME/bin:$PATH"`
- **`docker: Cannot connect to daemon`:** open Docker Desktop and wait for it to start.
- **`Address already in use` on 5003:** run `lsof -ti:5003 | xargs kill`
- **`imagePullBackOff` in Kubernetes:** make sure you ran `~/bin/kind load docker-image fas-app:latest --name fas` after building.
- **Grafana shows no data:** confirm Prometheus is running and the data source URL is `http://fas-prometheus:9090` (the Docker Compose service name, not localhost).
