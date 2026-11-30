# FAS-X Run Guide

Everything here has been tested and verified on macOS (Apple Silicon, arm64).

---

## Prerequisites

| Tool | Required | How to check |
|---|---|---|
| Python 3.11+ | Yes | `python3 --version` |
| pip | Yes | `pip3 --version` |
| Docker Desktop | For monitoring and k8s | `docker --version` |
| kubectl | For k8s | `kubectl version --client` |
| kind (at ~/bin/kind) | For k8s cluster | `~/bin/kind version` |

**macOS note:** Ports 5000 and 5001 are reserved by AirPlay Receiver. This project uses port **5003**.

---

## 1. Install dependencies

```bash
cd /Users/paramesh502/Documents/cloud_endsem_clean/review2
pip3 install -r requirements.txt --break-system-packages
```

---

## 2. Run the Flask dashboard (always needed first)

```bash
cd /Users/paramesh502/Documents/cloud_endsem_clean/review2
python3 app.py
```

Open: **http://127.0.0.1:5003**

If port 5003 is busy:
```bash
lsof -ti:5003 | xargs kill 2>/dev/null
python3 app.py
```

### Verify it's running
```bash
curl http://127.0.0.1:5003/health
# Expected: {"port":5003,"status":"ok"}

curl http://127.0.0.1:5003/metrics | head -5
# Expected: # HELP fas_energy_kwh ...
```

---

## 3. Run experiments

### Isolation experiment (prediction vs consolidation — 2×2 factorial)
```bash
cd /Users/paramesh502/Documents/cloud_endsem_clean/review2
python3 run_experiments.py isolate --seeds 1 2 3 --hours 6
```
Results saved to `results/isolate_raw.csv`

### Main comparison (all 15+ policies)
```bash
python3 run_experiments.py main --seeds 1 2 3
```
Results saved to `results/main_raw.csv`

### u_wake sensitivity sweep
```bash
python3 run_experiments.py uwake --seeds 1 2 3 --hours 6
```

### Migration energy sensitivity sweep
```bash
python3 run_experiments.py migenergy --seeds 1 2 3 --hours 6
```

### With real Alibaba trace (put CSVs in ../data/alibaba-trace-2017/)
```bash
python3 run_experiments.py main --trace-dir ../data/alibaba-trace-2017 --seeds 1 2 3 4 5
```
Results saved to `results_real/`

### Run all experiments (takes ~25 min)
```bash
python3 run_experiments.py all --seeds 1 2 3
```

### Generate plots only (from existing results)
```bash
python3 run_experiments.py plots
python3 plot_results.py
```

---

## 4. Run tests

```bash
cd /Users/paramesh502/Documents/cloud_endsem_clean/review2
python3 -m pytest tests/ -q
# Expected: 36 passed, 13 skipped
# (13 skipped = real Alibaba trace not present — that's normal)
```

---

## 5. Prometheus + Grafana monitoring

**Requires Docker Desktop to be open and running.**

```bash
cd /Users/paramesh502/Documents/cloud_endsem_clean/review2/k8s/monitoring
docker compose up -d
```

### Verify
```bash
curl http://localhost:9090/-/healthy
# Expected: Prometheus Server is Healthy.

curl http://localhost:3000/api/health
# Expected: {"database":"ok",...}
```

**URLs:**
- Prometheus: http://localhost:9090
- Grafana: http://localhost:3000 (login: admin / admin)

**Check Prometheus is scraping Flask:**
```bash
# Flask must be running on port 5003 first (Step 2)
# Then visit: http://localhost:9090/targets
# fas-simulator should show State: UP
```

### Set up Grafana dashboard
1. Open http://localhost:3000 → login admin/admin
2. Left sidebar → **Connections** → **Data sources** → **Add data source**
3. Choose **Prometheus** → URL: `http://fas-prometheus:9090` → **Save & test**
4. Left sidebar → **Dashboards** → **New** → **Import**
5. Upload: `review2/k8s/monitoring/grafana-dashboard.json`
6. Select the Prometheus data source → **Import**

**Note:** node-exporter target will show as DOWN — that's expected (Node Exporter not installed). Only fas-simulator needs to be UP.

### Stop monitoring
```bash
cd /Users/paramesh502/Documents/cloud_endsem_clean/review2/k8s/monitoring
docker compose down
```

---

## 6. Kubernetes with kind

**Requires Docker Desktop running.**

### Add kind to PATH (required every terminal session)
```bash
export PATH="$HOME/bin:$PATH"
```

### Create the 5-node cluster
```bash
cd /Users/paramesh502/Documents/cloud_endsem_clean/review2
bash k8s/setup.sh
```
Expected output ends with: `SUCCESS: kind cluster 'fas' is up and all nodes are Ready.`

### Build and load the Docker image
```bash
export DOCKER_HOST="unix://$HOME/.docker/run/docker.sock"
docker build -t fas-app:latest .
~/bin/kind load docker-image fas-app:latest --name fas
```
The `kind load` step takes 1–2 minutes (loads image into all 6 nodes).

### Deploy to Kubernetes
```bash
kubectl apply -f k8s/deploy/
```

### Check deployment
```bash
kubectl get pods -n fas
# Expected: fas-app-XXXXX   1/1   Running   0   ...
# Pod must show 1/1 (Ready). If it shows 0/1, wait 15 seconds and check again.

kubectl get services -n fas
# Expected: fas-app-service   NodePort   ...   5003:30003/TCP
```

### Access the app through Kubernetes
```bash
kubectl port-forward svc/fas-app-service 5003:5003 -n fas
```
Open: http://127.0.0.1:5003

### View pod logs
```bash
kubectl logs -n fas -l app=fas-app --tail=20
# Expected: * Running on http://0.0.0.0:5003
```

### Generate and replay scheduling plans
```bash
python3 run_experiments.py k8s5 --hours 6
# Generates results/k8s5_plan_FAS_PMT.json and results/k8s5_plan_FASpC.json

# Preview commands without running them
python3 k8s/replay.py results/k8s5_plan_FAS_PMT.json --dry-run

# Apply to live cluster (runs for ~20 seconds with --speedup 600)
python3 k8s/replay.py results/k8s5_plan_FAS_PMT.json --apply --speedup 600 --cleanup
```

### Tear down cluster
```bash
bash k8s/teardown.sh
```

---

## 7. Check everything at once

```bash
cd /Users/paramesh502/Documents/cloud_endsem_clean/review2
bash verify.sh
```

Expected output:
```
1. Python app (port 5003): OK
2. Prometheus (port 9090): OK          ← only if docker compose up -d was run
3. Grafana (port 3000): OK             ← only if docker compose up -d was run
4. Docker daemon: OK                   ← only if Docker Desktop is open
5. kind binary: OK
6. kubectl: OK
7. kind cluster 'fas': OK (running)    ← only if setup.sh was run
8. Tests: 36 passed, 13 skipped
```

---

## 8. Review 1 (base paper)

```bash
cd /Users/paramesh502/Documents/cloud_endsem_clean/review1
python3 app.py
```
Open: http://127.0.0.1:5003

**Note:** Cannot run Review 1 and Review 2 at the same time (both use port 5003).

---

## Troubleshooting

| Problem | Fix |
|---|---|
| `Address already in use` on port 5003 | `lsof -ti:5003 \| xargs kill` |
| `kind: command not found` | `export PATH="$HOME/bin:$PATH"` |
| Docker build error (no path) | Make sure you're in `review2/` before `docker build -t fas-app:latest .` |
| Pod shows `0/1` (not Ready) | Wait 15 sec, check `kubectl logs -n fas -l app=fas-app` |
| Prometheus target shows DOWN | Make sure Flask is running: `python3 app.py` |
| `docker: Cannot connect to daemon` | Open Docker Desktop and wait for the whale icon to stop animating |
| `kind load` takes >2 min | Normal — it loads the image into all 6 cluster nodes |
| Grafana panels empty | Make sure Prometheus data source URL is `http://fas-prometheus:9090` (not localhost) |

---

## What is simulated vs measured

| Component | Status |
|---|---|
| Energy consumption | **Modelled** using linear power model P(u) = P_idle + (P_max - P_idle) × u |
| Temperature / thermal | **Modelled** using heat recirculation matrix (not measured with sensors) |
| Migration time and energy | **Modelled** using assumed constants (gamma_net = 2000 J/GB) |
| Workload | **Real** Alibaba Cluster Trace V2017 (or synthetic generator) |
| Scheduling decisions | **Real** algorithm implementation |
| Kubernetes pod placement | **Real** kubectl apply via replay script |
| Physical power meter | Not available |
