# Fragmentation-Aware Resource Scheduling for Energy-Efficient Cloud Data Centers

Implementation and extension of the paper:
> Beena et al., "Idle Fragmentation-Aware Resource Scheduling for Hyperscale Energy-Efficient Cloud Data Centers", IEEE Open Journal of Computer Society, Vol. 7, 2026. DOI: 10.1109/OJCS.2026.3699545

---

## Repository Structure

```
review1/        Base paper implementation (Review 1)
review2/        Extended research contributions (Review 2)
```

---

## Review 1 — Base Paper Implementation

Implements the four schedulers from the paper and evaluates them on the Alibaba Cluster Trace V2017.

See [`review1/README.md`](review1/README.md) for full details.

**Schedulers:** First-Fit, Best-Fit Decreasing, DRF, FAS (proposed)
**Key result:** FAS frees 51 nodes via greedy consolidation, saving 27% energy

### Quick start

```bash
cd review1
pip install -r requirements.txt

# Download dataset first (see review1/README.md)

python main.py          # CLI — prints comparison table
python app.py           # Web UI at http://127.0.0.1:5000
```

---

## Review 2 — Research Extensions

Extends FAS with three novel contributions addressing limitations the paper itself acknowledges:

| Limitation in paper | Our extension | Module |
|---|---|---|
| Reactive, no workload prediction | **Predictive scheduling** — online demand forecasting drives placement | `fasx/predict.py` |
| Migration overhead assumed negligible | **Migration-cost-aware consolidation** — explicit energy/time cost model | `fasx/migration.py` |
| Linear IT-only power, no cooling | **Thermal-aware optimization** — heat recirculation + CRAC COP model | `fasx/thermal.py` |
| No SLA differentiation during placement or migration | **SLA-aware scheduling** — crowding penalty for long jobs, skip near-completion migrations | `fasx/scoring.py`, `fasx/consolidation.py` |

See [`review2/README.md`](review2/README.md) for full details and results.

**15 scheduling policies compared**, 46 automated tests, real Alibaba trace experiments.

### Quick start

```bash
cd review2
pip install -r requirements.txt

# Run tests (synthetic workload, no dataset needed)
python -m pytest tests/ -q

# Full experiments (synthetic)
python run_experiments.py main --seeds 1 2 3

# FAS+SLA vs FAS+C (1 seed)
python run_experiments.py main --seeds 1 --policies FAS+SLA FAS+C

# With real Alibaba data
python run_experiments.py main --trace-dir ../data/alibaba-trace-2017 --seeds 1 2 3 4 5
```

### Monitoring (Prometheus + Grafana)

No Kubernetes cluster needed — only Docker Desktop.

```bash
# Start the Flask app (exposes /metrics on port 5000)
python app.py

# In a second terminal, start Prometheus + Grafana
cd k8s/monitoring
docker compose up -d    # Prometheus: http://localhost:9090 | Grafana: http://localhost:3000
```

Import `review2/k8s/monitoring/grafana-dashboard.json` into Grafana for the pre-built dashboard.
See `review2/k8s/README.md` → "Local Monitoring" for the full import instructions.

### Kubernetes validation (kind)

Requires Docker Desktop and kind:
```bash
mkdir -p ~/bin
curl -Lo ~/bin/kind https://kind.sigs.k8s.io/dl/v0.23.0/kind-darwin-arm64 && chmod +x ~/bin/kind
export PATH="$HOME/bin:$PATH"
# From review2/:
bash k8s/setup.sh       # create 5-node kind cluster (Docker must be running)
python run_experiments.py k8s5
python k8s/replay.py results/k8s5_plan_FAS_PMT.json --dry-run
bash k8s/teardown.sh    # delete cluster when done
```

---

## Dataset

Both reviews use the **Alibaba Cluster Trace V2017** (~1,313 real servers, 12-hour production trace).

```bash
mkdir -p data
curl -L -o data/alibaba-trace-2017.tar.gz \
  http://aliopentrace.oss-cn-beijing.aliyuncs.com/v2017Traces/alibaba-trace-2017.tar.gz
tar -xzf data/alibaba-trace-2017.tar.gz -C data/
```

Point both reviews at `../data/alibaba-trace-2017/` or set `FASX_TRACE_DIR`.

---

## Paper

[`Idle_Fragmentation-Aware_Resource_Scheduling_for_Hyperscale_Energy-Efficient_Cloud_Data_Centers.pdf`](Idle_Fragmentation-Aware_Resource_Scheduling_for_Hyperscale_Energy-Efficient_Cloud_Data_Centers%20(1).pdf)
