# Predictive, Migration- and Thermal-Aware Fragmentation-Based Resource Management for Energy-Efficient Cloud Data Centers

Extension of *"Idle Fragmentation-Aware Resource Scheduling for Hyperscale Energy-Efficient Cloud Data Centers"*
(Beena et al., IEEE OJ-CS 2026) - the **FAS** paper - with the three limitations the paper itself lists, plus an SLA-aware extension:

| Paper limitation | Our extension | Module |
|---|---|---|
| Reactive, no workload prediction | **Predictive**: online demand forecasting + uncertainty bound drives drain / keep-idle / proactive wake-up | `fasx/predict.py` |
| Migration overhead assumed "negligible" (2,475 migrations!) | **Migration-aware**: explicit migration time/downtime/energy model, net-benefit rule, migrate-or-wait, cooldown | `fasx/migration.py`, `fasx/consolidation.py` |
| Linear IT-only power model, no cooling | **Thermal-aware**: heat-recirculation + CRAC COP model, thermal term in placement score, cooling-aware drain benefit | `fasx/thermal.py` |
| No SLA differentiation during placement or migration | **SLA-aware**: crowding penalty for long jobs on busy nodes, skips migration of long jobs past 50 % of their estimated duration | `fasx/scoring.py`, `fasx/consolidation.py` |

## Repository layout

```
fasx/                 NEW extended project (everything below runs from here)
  config.py           all parameters (assumptions are marked ASSUMPTION) + the 17 policy configurations
  workload.py         synthetic generator (calibrated to paper: p75 task = 0.70 core / 0.0085 mem)
                      + loader for the REAL Alibaba cluster-trace-v2017 CSVs
  simulator.py        time-stepped engine: arrivals, departures, power states, energy/thermal/SLA accounting
  scoring.py          FF / BF / DRF / FAS / FAS-SLA placement scores (paper Alg. 1 + SLA extension)
  consolidation.py    paper's greedy consolidation (Alg. 2, bug-fixed) + our "smart" controller
  predict.py          last / EWMA / Holt / ARIMA(p,1,0) / MLP forecasters with uncertainty
  migration.py        live-migration cost model
  thermal.py          thermal + cooling model
run_experiments.py    reproduces every table and figure     analyze.py   paired comparison vs paper
results/              SYNTHETIC-workload tables and figures (generated; not committed)
results_real/         REAL Alibaba v2017 tables and figures (generated; not committed; provenance in docs/REAL_DATA.md)
data/                 put the real trace CSVs in data/alibaba-trace-2017/ (not bundled)
tests/                36 unit tests + 13 real-data tests = 49 total              docs/EXTENSION.md   math, assumptions, notes for the report
k8s/                  Kubernetes validation (kind 5-node cluster + replay script)
app.py                Flask dashboard + /metrics (port 5003)
main.py               Review-1 CLI on the real trace (imports ../review1/src)
```

## Quick start

```bash
pip install -r requirements.txt
python -m pytest tests -q                       # 49 tests; the 13 real-data ones skip without the trace
python run_experiments.py main --seeds 1 2 3    # main comparison + ablation  (~40 s per seed)
python run_experiments.py main --seeds 1 --policies FAS+SLA FAS+C   # FAS+SLA vs paper
python run_experiments.py all                   # everything (~25 min, 1 core); use --append to resume per seed
python analyze.py                               # paired comparison vs the paper
```

### Using the REAL Alibaba trace (integrated and run - see `docs/REAL_DATA.md`)
Put the six CSVs in `data/alibaba-trace-2017/` (not bundled), then:
```bash
python run_experiments.py paperstats --trace-dir data/alibaba-trace-2017
python run_experiments.py main --trace-dir data/alibaba-trace-2017 --seeds 1 2 3 4 5   # -> results_real/
FASX_TRACE_DIR=data/alibaba-trace-2017 python -m pytest tests -q                         # all 49 tests run
```
Without `--trace-dir` everything still runs on the synthetic generator (results in `results/`, unchanged). The Review-1 CLI/Flask UI
(`main.py`, `app.py`) also run on the real files from the same folder.

## What was fixed vs. the Review-1 code
1. **No time dimension** -> new time-stepped simulator (arrivals, departures, 5-min steps).
2. **Consolidation woke cold nodes and migrated 100 % of jobs** (First-Fit over *all* nodes) -> destinations are active nodes only;
   "nodes freed" and migrations are counted correctly.
3. **Energy ignored background load / unfair baselines** (only FAS consolidated) -> every policy powers off *empty* nodes after a
   timeout; FF+C and BF+C baselines added.
4. **RFI alone is a weak metric** (scale-free: tiny leftovers score ~1) -> added *stranded-capacity* metric.
5. Perfect-fit placement gets RFI = 0 (the literal paper formula gives 1 because of its epsilon).

## Results on the REAL Alibaba v2017 workload (48 sampled real machines x 15.5 h, ~353 K real instances, 5 seeds, paired vs the paper's FAS+C)

*These were not re-run during the Dec 2026 review (the 243 MB trace was not downloaded); they are as originally reported.*

| Policy | Energy | Migrations | SLA violations |
|---|---|---|---|
| FF / BF | **-5.6 % / -6.3 %** (5/5 seeds) | 0 | -65 % |
| FAS (no consolidation) | +27.8 % | 0 | -93 % |
| **FAS+C = paper** | 136.9 kWh | 9,585 | 8.65 % |
| FAS+T | **-3.5 %** (5/5) | -30 % | -34 % |
| FAS+MT | **-1.2 %** (5/5) | **-78 %** | -49 % |
| FAS-PMT (all three) | +1.7 % (0/5) | **-86 %** | **-75 %** |

**Read this honestly: on the real data the paper's FAS does not win on energy in our simulator** (FF/BF are 5-6 % cheaper). FAS+C has the
lowest IT+cooling energy (113.1 vs 129.3 kWh for FF) but its ~9,600 migrations (41 TB) cost 24 kWh under our *assumed* 2,000 J/GB network
energy; at <= 500 J/GB it beats FF. Our extensions cut migrations 78-88 % and SLA violations 49-76 %; only the thermal extension saves total
energy. Predictive forecasting is much harder on real demand than on synthetic. Full discussion, caveats and the FAS score-term diagnosis:
`docs/REAL_DATA.md`; tables: `results_real/main_table.md`, `paired_vs_paper.md`, `extra_tables.md`, `real_vs_synthetic.md`,
`paper_replication.md`; figures `results_real/fig*.png`.

## Results on the SYNTHETIC workload (48 nodes x 24 h, 5 seeds, paired vs the paper's FAS+C)

Re-run in Dec 2026 with `python run_experiments.py main --seeds 1 2 3 4 5 && python analyze.py`
(Python 3.12, numpy 2.5, pandas 3.1). Every conclusion below matched the original run; individual
figures moved by up to about a point, except FAS+SLA (see below).

| Policy | Energy (IT+cooling) | Cooling | Migrations | Wake-ups | SLA violations |
|---|---|---|---|---|---|
| FAS (no consolidation) | +11.6 % | +16.6 % | 0 | -60 % | -52 % |
| **FAS+C = paper** | 281.4 kWh | 69.6 kWh | 4,307 | 78 | 5.2 % |
| FAS+P (predictive) | +5.0 % | +8.2 % | -10 % | +17 % | **-91 %** |
| FAS+M (migration-aware) | +1.5 % | +2.7 % | **-48 %** | -27 % | -21 % |
| FAS+T (thermal-aware) | **-3.5 %** (5/5 seeds) | **-14.0 %** | +31 % | -1 % | +1 % |
| **FAS+MT** | **-1.9 %** (5/5) | **-10.0 %** | **-47 %** | **-29 %** | -23 % |
| **FAS-PMT (all three)** | +1.6 % (0/5 lower) | -5.7 % (5/5) | -37 % (5/5) | +19 % | **-91 %** (5/5) |
| FAS+SLA | +38.6 % (0/5 lower) | +54.8 % | +387 % | -20 % | -11 % (4/5) |

Full tables: `results/main_table.md`, `results/paired_vs_paper.md`, `results/extra_tables.md`; figures `results/fig*.png`.

### Honest reading of the results
* **The full system does NOT beat the paper on energy** (+1.6 %). It buys a **91 % cut in SLA violations**, **37 % fewer migrations**
  and **5.7 % less cooling energy** for ~1.6 % more energy. If energy is the only goal, **FAS+MT** is the best variant
  (energy, migrations, wake-ups all better than the paper in 5/5 seeds).
* **SLA-aware (FAS+SLA) is not worth it as implemented:** it trims SLA violations by 11 % but uses 39 % more energy and ~5x the
  migrations (21,309 vs 4,342 on seed 1). An earlier version of this README reported -26 % SLA from seed 1 alone; that does not reproduce.
* `FAS+PC` is configured identically to `FAS+P` in `fasx/config.py` and gives identical results.
* **Thermal-aware** is the only extension that saves energy by itself. Its benefit scales with how strong the hotspot effect is
  (-1.0 % / -3.2 % / -4.8 % for recirculation scale x0.25 / x0.5 / x1.0; `fig6`). The recirculation matrix is a **synthetic assumption**.
* **Migration-aware** halves migrations. The paper's "negligible migration cost" assumption breaks down as cost grows
  (`fig4`): at 100x cost the paper's FAS+C migrates 4,373 times regardless, while FAS-PMT does 632 (-86 %).
* **Predictive: the benefit is proactive capacity, not forecasting skill.** At the same safety margin, a naive last-value predictor
  matches AR (energy 300.4 vs 304.5 kWh, SLA 1.1 % vs 0.4 %), and AR's offline MAPE equals persistence (3.62 % vs 3.68 %).
  Aggregate demand is smooth in our workload. Expect more benefit from forecasting on the real (burstier) trace - run it and see.
  The 90 % upper bound actually covers only ~68 % of outcomes (multi-step error underestimated) - a known weakness.
* Design parameters (z = 0.5, migrate-or-wait rule) were tuned on seed 100; all reported results use seeds 1-5.
* In tiny/short runs (12 nodes x 4 h) migration-aware can migrate *more* than the paper (documented in the test).
* SLA = job waits > 30 s for a node to boot, or cumulative migration downtime > 2 s. Boot (120 s) is an assumption.

## Kubernetes (the paper's 5-node validation)
See `k8s/README.md` for full step-by-step instructions. `python run_experiments.py k8s5` writes the 120-pod / 5-node plans; `k8s/replay.py` applies them to a
kind cluster (or prints the `kubectl` commands with `--dry-run`). Energy/temperature are modelled, not measured.
**The live `--apply` path has not been run against a real cluster** (dry-run only, no cluster was available while building).

**kind installation (macOS arm64)** — `/usr/local/bin` requires sudo, so install to `~/bin`:
```bash
mkdir -p ~/bin
curl -Lo ~/bin/kind https://kind.sigs.k8s.io/dl/v0.23.0/kind-darwin-arm64 && chmod +x ~/bin/kind
export PATH="$HOME/bin:$PATH"
```
See `k8s/README.md` for the complete step-by-step (start Docker → create cluster → replay → teardown) and
the `k8s/setup.sh` / `k8s/teardown.sh` helper scripts.

## Monitoring (Prometheus + Grafana)
See `k8s/monitoring/` and the "Local Monitoring" section in `k8s/README.md`.

**Works locally — no Kubernetes cluster required.** Needs Docker Desktop only.

```bash
python app.py                   # exposes /metrics on port 5003
cd k8s/monitoring
docker compose up -d            # Prometheus :9090, Grafana :3000 (admin/admin)
```

The `/metrics` endpoint reads `results_real/main_raw.csv` (or `results/main_raw.csv`) and exposes:

| Prometheus metric | Description |
|---|---|
| `fas_energy_kwh{policy="…"}` | Total energy in kWh |
| `fas_migrations_total{policy="…"}` | Migration count |
| `fas_sla_violation_rate{policy="…"}` | SLA violation rate (0–1) |
| `fas_mean_rfi{policy="…"}` | Mean RFI score |
| `fas_avg_active_nodes{policy="…"}` | Average active nodes |
| `fas_mean_util_active{policy="…"}` | Mean CPU utilisation on active nodes |

Import `k8s/monitoring/grafana-dashboard.json` into Grafana to get the pre-built dashboard.

**Note on time-series panels:** The `/metrics` endpoint returns aggregated averages from the CSV, not live samples collected over time.
As a result, the three time-series panels (RFI over time, active nodes over time, CPU utilisation over time) display flat horizontal lines
rather than changing curves. This is by design: the simulator produces batch results, not a streaming signal.
To see genuine time-series data, run the simulator directly and inspect `results_real/timeseries.json` or the Flask `/api/timeseries` endpoint.

**What requires a live cluster vs works locally:**
- Generating result CSVs, running the Flask dashboard, the `/metrics` endpoint, Prometheus + Grafana: all **local**, no cluster needed.
- `kind create cluster`, `kubectl` commands, `k8s/replay.py --apply`: require Docker + kind cluster running.
- CRIU live migration, in-cluster scheduler plugin: not implemented (noted in `k8s/README.md`).
