# Kubernetes validation (the paper's 5-node / 120-pod test)

Order of work: the simulator produces all results; Kubernetes only **validates** that the final algorithm's decisions
can be executed on a real cluster (as in the paper). Nothing here is needed to reproduce the results.

## 1. Create a 5-worker cluster (Docker + kind)
```bash
kind create cluster --name fas --config k8s/kind-5node.yaml
kubectl get nodes            # fas-worker ... fas-worker5
pip install kubernetes
```
## 2. Generate the plans (simulator decisions for 120 pods on 5 nodes)
```bash
python run_experiments.py k8s5          # -> results/k8s5_plan_FASpC.json (paper)  and  k8s5_plan_FAS_PMT.json (ours)
```
Real-data variant (120 pods built from real Alibaba instances, duration >= 300 s):
```bash
python run_experiments.py k8s5 --trace-dir data/alibaba-trace-2017     # -> results_real/k8s5_plan_*.json
```
(lightly loaded: real pods are small, so only 1-2 of the 5 nodes are active; simulator: FAS+C 16 migrations, FAS-PMT 8)

## 3. Replay
```bash
python k8s/replay.py results/k8s5_plan_FAS_PMT.json --dry-run                 # print kubectl commands only
python k8s/replay.py results/k8s5_plan_FASpC.json   --apply --speedup 600 --cleanup
python k8s/replay.py results/k8s5_plan_FAS_PMT.json --apply --speedup 600 --cleanup
```
`--speedup 600` = 10 simulated minutes per real second (3 h of events in ~20 s). Tune `--cpu-scale` (k8s CPUs per simulated core,
default 0.25) and `--mem-unit-gib` (default 4) so the pods fit your kind nodes (each kind node reports your whole host's CPU/RAM).

Mapping: place = Pod with `spec.nodeName` (the FAS decision bypasses kube-scheduler), migrate = delete + recreate on the target,
power-off = cordon + annotation `fas/power=off`, wake = uncordon. Pods are `sleep` containers that only hold resource *requests*.

## What to report
* pods-per-node after consolidation (printed as expected vs live) and the number of nodes left idle/cordoned;
* migrations: paper FAS+C vs FAS-PMT (simulator: 15 vs 3 for this scenario);
* energy: **modelled** with the linear power model from the node utilisation actually reached (no power meter on a laptop).

## Limitations (say these in the report)
Live apply path untested here (no cluster in the build sandbox); replay executes the simulator's plan rather than running as an
in-cluster scheduler; migration = delete/recreate (stateless pods), not CRIU live migration.
A real in-cluster version would be a scheduler plugin / controller using the same `fasx` scoring + consolidation code.
