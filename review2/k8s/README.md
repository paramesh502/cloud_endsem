# Kubernetes validation (the paper's 5-node / 120-pod test)

Order of work: the simulator produces all results; Kubernetes only **validates** that the final algorithm's decisions
can be executed on a real cluster (as in the paper). Nothing here is needed to reproduce the results.

---

## Installing kind (macOS arm64)

`/usr/local/bin` may require `sudo` on macOS. Install to `~/bin` instead:

```bash
mkdir -p ~/bin
curl -Lo ~/bin/kind https://kind.sigs.k8s.io/dl/v0.23.0/kind-darwin-arm64
chmod +x ~/bin/kind
# Make it available in your shell:
export PATH="$HOME/bin:$PATH"       # add to ~/.zshrc to persist
kind version                        # should print: kind v0.23.0 ...
```

If you have sudo available and prefer `/usr/local/bin`:
```bash
sudo curl -Lo /usr/local/bin/kind https://kind.sigs.k8s.io/dl/v0.23.0/kind-darwin-arm64
sudo chmod +x /usr/local/bin/kind
```

---

## Full step-by-step: from start Docker to pods running

> **Important:** Docker daemon must be running before `kind create cluster`.

### Step 1 — Start Docker Desktop

1. Open Docker Desktop from Applications (or the menu bar whale icon).
2. Wait until the whale icon in the menu bar stops animating (Docker is ready).
3. Confirm: `docker info` should print engine details without error.

### Step 2 — Install kind (if not done yet)

See the installation section above.

### Step 3 — Create the cluster

```bash
cd /path/to/review2          # project root
bash k8s/setup.sh            # idempotent: skip if cluster already exists
```

The script will:
1. Check Docker is running (exit with an error if not).
2. Create the kind cluster `fas` from `k8s/kind-5node.yaml` (1 control-plane + 5 workers).
3. Wait for all nodes to be Ready (`kubectl wait --for=condition=Ready nodes --all --timeout=120s`).
4. Print a success message.

Alternatively, run manually:
```bash
kind create cluster --name fas --config k8s/kind-5node.yaml
kubectl get nodes            # fas-worker ... fas-worker5
pip install kubernetes
```

### Step 4 — Generate the plans (simulator decisions for 120 pods on 5 nodes)

```bash
python run_experiments.py k8s5          # -> results/k8s5_plan_FASpC.json  and  k8s5_plan_FAS_PMT.json
```

Real-data variant (120 pods built from real Alibaba instances, duration >= 300 s):
```bash
python run_experiments.py k8s5 --trace-dir data/alibaba-trace-2017
```

### Step 5 — Replay

```bash
python k8s/replay.py results/k8s5_plan_FAS_PMT.json --dry-run                 # print kubectl commands only
python k8s/replay.py results/k8s5_plan_FASpC.json   --apply --speedup 600 --cleanup
python k8s/replay.py results/k8s5_plan_FAS_PMT.json --apply --speedup 600 --cleanup
```

`--speedup 600` = 10 simulated minutes per real second (3 h of events in ~20 s). Tune `--cpu-scale` (k8s CPUs per simulated core,
default 0.25) and `--mem-unit-gib` (default 4) so the pods fit your kind nodes (each kind node reports your whole host's CPU/RAM).

Mapping: place = Pod with `spec.nodeName` (the FAS decision bypasses kube-scheduler), migrate = delete + recreate on the target,
power-off = cordon + annotation `fas/power=off`, wake = uncordon. Pods are `sleep` containers that only hold resource *requests*.

### Step 6 — Teardown

```bash
bash k8s/teardown.sh         # kind delete cluster --name fas
```

---

## What to report

* pods-per-node after consolidation (printed as expected vs live) and the number of nodes left idle/cordoned;
* migrations: paper FAS+C vs FAS-PMT (simulator: 15 vs 3 for this scenario);
* energy: **modelled** with the linear power model from the node utilisation actually reached (no power meter on a laptop).

## Limitations (say these in the report)

Live apply path untested here (no cluster in the build sandbox); replay executes the simulator's plan rather than running as an
in-cluster scheduler; migration = delete/recreate (stateless pods), not CRIU live migration.
A real in-cluster version would be a scheduler plugin / controller using the same `fasx` scoring + consolidation code.

---

## Local Monitoring (no cluster needed)

You can run Prometheus + Grafana locally using Docker Compose to visualise simulator metrics
**without** a Kubernetes cluster. Only Docker Desktop is required.

### Start the monitoring stack

```bash
cd k8s/monitoring
docker compose up -d
```

This starts:
- **Prometheus** at [http://localhost:9090](http://localhost:9090) — scrapes the Flask app's `/metrics` endpoint.
- **Grafana** at [http://localhost:3000](http://localhost:3000) — login: `admin` / `admin`.

### Run the Flask app so Prometheus can scrape it

The Flask app must be running to expose metrics. From the project root:

```bash
python app.py          # starts on port 5000
```

Prometheus will scrape `http://localhost:5000/metrics` every 15 s. You need `results_real/main_raw.csv`
(or `results/main_raw.csv`) to exist. Generate it first if needed:
```bash
python run_experiments.py main --seeds 1 2 3
```

### Import the Grafana dashboard

1. Open Grafana at [http://localhost:3000](http://localhost:3000), log in as `admin` / `admin`.
2. Click **+** (left sidebar) → **Import**.
3. Click **Upload JSON file** and select `k8s/monitoring/grafana-dashboard.json`.
4. Set the datasource to **Prometheus** and click **Import**.

The dashboard shows: energy per policy (bar), migration count (bar), SLA violation rate (bar),
mean RFI over time (time series), active nodes over time (time series), CPU utilisation (time series).

> **Known limitation:** The three time-series panels display flat horizontal lines because `/metrics` always returns
> the same aggregated CSV averages rather than a live changing signal. The simulator produces batch results, not a
> streaming signal. Use the Flask `/api/timeseries` endpoint or `results_real/timeseries.json` for genuine time-series data.

### Stop the monitoring stack

```bash
cd k8s/monitoring
docker compose down
```
