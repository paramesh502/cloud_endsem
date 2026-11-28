# Using the REAL Alibaba cluster-trace-v2017

Everything in `results_real/` was produced from the real files (provenance: `results_real/provenance_seed*.json`,
`real_data_profile.json`; every row of the CSVs carries `source = alibaba-v2017`). Synthetic results in `results/` are unchanged.

## How each of the six files is used
| File (rows) | Used? | How |
|---|---|---|
| `server_event.csv` (1,352) | **yes** | node capacities: 1,313 machines, all 64 cores, memory 0.69 (1,300) / 1.0 (12) / 0.5748 (1); `cfg.n_nodes` machines are sampled |
| `batch_task.csv` (80,553) | **yes** | `plan_cpu` (100 = 1 core) and `plan_mem` per task; tasks with empty plan (Waiting/Running) are dropped |
| `batch_instance.csv` (16,094,656) | **yes** | the job stream: arrival = real `start`, duration = real `end - start`; only `Terminated` instances with `end > start` that join a task with a plan (10,332,120 usable, 64 %) |
| `server_usage.csv` (187,963) | **yes, analyses** | paper-statistics replication (`paper_replication.md`) and real measured CPU/memory series for forecaster validation |
| `container_event.csv` (11,102) | profiled only | 11,089 online services, 10,896 created at t=0, **no destroy events**; requests = 81 % of cluster CPU, 90 % of memory -> pinned long-running services, not part of the scheduled job stream |
| `container_usage.csv` (1,480,906) | not used | row count only; its column semantics were not verified |

## What the loader does (`fasx/workload.py: load_alibaba`)
* **Window**: trace seconds `[start_s, start_s + hours*3600)`, default `[3600, 59400)` = 15.5 h. Batch instance starts only span
  ~0-60,000 s, so a 24 h window would end with an empty cluster. Instances already running at `start_s` are *warm* jobs (steady-state start).
* **Scaling**: the simulated cluster is a 1/N replica: `cfg.n_nodes` (48) real machines are sampled and every instance is kept with
  probability `p = load_scale * 48/1313` (independent thinning keeps the real burst structure). Check (in provenance): full real cluster
  batch load 16.1 % CPU / 34.0 % memory vs sampled replica 16.0 % / 33.7 %.
* The real job->machine assignment is ignored; instances larger than the smallest node are dropped (0 in practice).
* **Cache**: `batch_instance.csv` is parsed once (~20 s) into `<data_dir>/.fasx_cache/instances_v1.npz` (invalidated if the files change).
* `target_util=` (old behaviour: thin to a chosen utilisation) and `start_hour=` remain as backward-compatible arguments.

## Simulator change needed for the real data
`SimConfig.exact_departures` (default **False**, so synthetic results are bit-identical to before). Real instances last a median 36 s but the
step is 300 s, so releasing resources only at step boundaries would inflate occupancy ~3x. With the flag, resources are freed at the exact end
time. `run_experiments.py` turns it on automatically with `--trace-dir`.

## Commands
```bash
export D=data/alibaba-trace-2017
python run_experiments.py paperstats  --trace-dir $D            # profile + paper statistics
python run_experiments.py main        --trace-dir $D --seeds 1 2 3 4 5     # ~3.5 min per seed (all 14 policies)
python run_experiments.py scoreablation|netenergy|migcost|predictors|zsweep|thermal|accuracy|k8s5 --trace-dir $D --seeds 1 2
python run_experiments.py main --trace-dir $D --policies FF,BF,DRF,FAS --seeds 1 --append   # subset, resumable
python analyze.py results_real ; python analyze.py results --compare results_real
```
Any single command should stay under a few minutes; use `--append` to build a result file seed by seed.

## What the real data shows (5 seeds, paired vs the paper's FAS+C; see `results_real/*.md`)
| Policy | Energy | Migrations | SLA violations |
|---|---|---|---|
| FF / BF | **-5.6 % / -6.3 %** (5/5 seeds) | 0 | -65 % |
| FAS (no consolidation) | +27.8 % | 0 | -93 % |
| FAS+C (paper) | 136.9 kWh | 9,585 | 8.65 % |
| FAS+T | -3.5 % (5/5) | -30 % | -34 % |
| FAS+MT | -1.2 % (5/5) | -78 % | -49 % |
| FAS-PMT | +1.7 % (0/5) | **-86 %** | **-75 %** |

1. **The paper's heuristic does not win on energy on the real workload in this simulator.** Plain FF/BF use 5-6 % less total energy than FAS+C.
2. **Why FAS (no consolidation) is worse than FF**: the RFI term of the score. Real jobs are memory-bound, so nodes always have unbalanced
   leftovers; FAS avoids filling them and spreads over ~50 % more nodes (`scoreablation`: 171 kWh / 34.9 nodes with the term vs 127.6 kWh /
   24.2 nodes without). It lowers RFI (0.37 vs 0.66) and boot-wait SLA violations at the price of energy - consistent with the paper's own Table 5.
3. **FAS+C has the lowest IT + cooling energy** (113.1 kWh excluding migration vs FF 129.3) but performs ~9,600 migrations (41 TB), mostly of
   jobs that live < 1 min. Its total depends on the **assumed network energy per GB (2,000 J/GB)**: at 0 / 500 J/GB it beats FF (112.7 / 118.3 vs
   128.4 kWh), at 2,000 it loses (135.3), at 8,000 it explodes. The migration-aware variants are robust (`netenergy`, `fig8`).
4. **Migration-aware** cuts migrations 78-88 %; at 100x migration cost FAS-PMT uses 142.0 kWh vs 220.5 for FAS+C (`migcost`, `fig4`).
5. **Thermal-aware** is the only extension that saves total energy by itself (-2.9 / -3.5 / -5.7 % for recirculation scale 0.25 / 0.5 / 1.0);
   the recirculation matrix is a synthetic assumption.
6. **Predictive**: real demand is far less predictable than the synthetic series. One-step MAPE: 25-30 % on real batch CPU demand,
   11-12 % on measured server CPU, 4-6 % on measured server memory (vs 3.6 % on the smooth synthetic series). **No forecaster is consistently
   better than persistence**: on the measured server series last-value is best or tied (MLP fails there: 22-31 %), while on the noisy batch
   demand EWMA (27.4 %) and the MLP (25.0 %) edge it (29.5 %). The 90 % upper bound covers 75-90 % of outcomes (MLP: 13-39 %). Inside the
   controller EWMA works best (138.5 kWh) and last-value worst (148.5). The safety margin is costly here (z = 0 / 0.5 / 1 / 2 ->
   136.1 / 141.3 / 159.2 / 196.6 kWh with SLA 3.8 / 2.1 / 1.0 / 0.6 %). **z = 0.5 was tuned on synthetic data and NOT re-tuned on the real trace.**
7. FAS-PMT's cooling energy is **+20 %** vs FAS+C on real data (it keeps ~6.6 more nodes powered for headroom); on synthetic data it was -6.6 %.

## Limitations specific to the real-data runs
* One cluster scale (48 sampled machines, 1/27 of the real cluster); one trace window; thinning removes real inter-job correlation across machines.
* Batch tier only (online services excluded, see above); real batch load is light (16 % CPU), so absolute kWh are not comparable with synthetic.
* Boot time (120 s) and the 30 s SLA start-delay threshold are assumptions; they are harsh for jobs whose median runtime is 36 s.
* Sweeps use 2 seeds (main comparison uses 5). `container_usage.csv` unused.
* Two paper statistics (23.33 tasks/machine; RFI mostly 0.6-0.8) could not be reproduced from the files (`paper_replication.md`).
* Kubernetes: `k8s5 --trace-dir` builds a 120-pod plan from real instances (duration >= 300 s, 3 h window); it is lightly loaded (1-2 of 5
  nodes active). The live `--apply` path is still untested against a real cluster.
