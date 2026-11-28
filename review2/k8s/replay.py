#!/usr/bin/env python3
"""
replay.py - execute a FAS plan on a real Kubernetes cluster.

The simulator (run_experiments.py k8s5) writes a *plan*: the ordered list of
decisions the scheduler made (place / migrate / finish / wake / drain / off).
This script applies those decisions to a live cluster, exactly like the paper's
"Python client deploys pods" experiment:

   place    -> create a Pod with spec.nodeName = target node (resource REQUESTS set)
   migrate  -> delete the Pod and re-create it on the destination node
   finish   -> delete the Pod
   drain    -> cordon the node (no new pods)
   off      -> cordon + annotate  fas/power=off   (node is "powered off" in the model)
   wake     -> uncordon + annotate fas/power=on

Pods are `sleep` containers: they only reserve CPU/memory requests, no real load.
Power / energy are NOT measured (a laptop cluster has no power meter or thermal
sensors) - they are computed from the same linear model as the paper, using the
node utilisation that the cluster actually reaches.

Usage
  python k8s/replay.py results/k8s5_plan_FAS_PMT.json --dry-run          # just print
  python k8s/replay.py results/k8s5_plan_FAS_PMT.json --apply --speedup 600
  python k8s/replay.py results/k8s5_plan_FASpC.json  --apply --speedup 600 --cleanup
"""
import argparse, json, sys, time
from collections import defaultdict


# ----------------------------------------------------------------------------- plan
def load(path):
    plan = json.load(open(path))
    plan["events"].sort(key=lambda e: e[0])
    return plan


class Tracker:
    """Local model of the cluster state implied by the plan; also integrates the
    paper's linear power model over time (IT power only)."""

    def __init__(self, plan):
        self.plan = plan
        self.jobs = {j["id"]: j for j in plan["jobs"]}
        self.on = [False] * plan["n_nodes"]
        self.where = {}
        self.used = [0.0] * plan["n_nodes"]
        self.t_prev, self.e_j, self.peak_active, self.min_active = 0.0, 0.0, 0, 10 ** 9
        self.migrations = 0

    def power(self):
        p = 0.0
        for k in range(self.plan["n_nodes"]):
            if self.on[k]:
                u = min(self.used[k] / self.plan["node_cpu"][k], 1.0)
                p += self.plan["p_idle"][k] + (self.plan["p_max"][k] - self.plan["p_idle"][k]) * u
        return p

    def apply(self, ev):
        t, typ, a = ev[0], ev[1], ev[2:]
        self.e_j += self.power() * (t - self.t_prev)
        self.t_prev = t
        if typ == "wake":
            self.on[a[0]] = True
        elif typ == "off":
            assert self.used[a[0]] < 1e-9, f"node {a[0]} powered off while holding pods"
            self.on[a[0]] = False
        elif typ == "place":
            j, k = a
            self.on[k] = True
            self.where[j] = k
            self.used[k] += self.jobs[j]["cpu"]
        elif typ == "migrate":
            j, s, d = a
            self.used[s] -= self.jobs[j]["cpu"]
            self.used[d] += self.jobs[j]["cpu"]
            self.where[j] = d
            self.migrations += 1
        elif typ == "finish":
            j, k = a
            self.used[k] -= self.jobs[j]["cpu"]
            self.where.pop(j, None)
        n = sum(self.on)
        self.peak_active = max(self.peak_active, n)
        self.min_active = min(self.min_active, n)

    def summary(self):
        return {"IT_energy_kWh_model": self.e_j / 3.6e6, "peak_active_nodes": self.peak_active,
                "min_active_nodes": self.min_active, "migrations": self.migrations}


# ------------------------------------------------------------------------ backends
def pod_manifest(job, node_name, gen, a):
    cpu_m = max(int(job["cpu"] * a.cpu_scale * 1000), 10)
    mem_mi = max(int(job["mem"] * a.mem_unit_gib * 1024), 8)
    return {
        "apiVersion": "v1", "kind": "Pod",
        "metadata": {"name": f"fas-job-{job['id']}-g{gen}", "namespace": a.namespace,
                     "labels": {"app": "fas-job", "fas/job": str(job["id"])}},
        "spec": {"nodeName": node_name, "restartPolicy": "Never", "terminationGracePeriodSeconds": 0,
                 "containers": [{"name": "job", "image": a.image, "command": ["sleep", "86400"],
                                 "resources": {"requests": {"cpu": f"{cpu_m}m", "memory": f"{mem_mi}Mi"}}}]},
    }


class DryRun:
    def __init__(self, a): self.a = a

    def create(self, m):
        r = m["spec"]["containers"][0]["resources"]["requests"]
        print(f"  kubectl run {m['metadata']['name']} --image={self.a.image} --overrides='nodeName={m['spec']['nodeName']}, "
              f"cpu={r['cpu']}, mem={r['memory']}'")

    def delete(self, name): print(f"  kubectl delete pod {name} -n {self.a.namespace} --grace-period=0 --force")
    def cordon(self, n): print(f"  kubectl cordon {n}")
    def uncordon(self, n): print(f"  kubectl uncordon {n}")
    def annotate(self, n, v): print(f"  kubectl annotate node {n} fas/power={v} --overwrite")
    def pods_per_node(self): return None
    def cleanup(self): print(f"  kubectl delete pods -l app=fas-job -n {self.a.namespace}")


class Live:
    def __init__(self, a):
        from kubernetes import client, config
        config.load_kube_config()
        self.v1, self.a = client.CoreV1Api(), a

    def create(self, m): self.v1.create_namespaced_pod(self.a.namespace, m)

    def delete(self, name):
        from kubernetes.client.rest import ApiException
        try:
            self.v1.delete_namespaced_pod(name, self.a.namespace, grace_period_seconds=0)
        except ApiException as e:
            if e.status != 404: raise

    def cordon(self, n): self.v1.patch_node(n, {"spec": {"unschedulable": True}})
    def uncordon(self, n): self.v1.patch_node(n, {"spec": {"unschedulable": False}})
    def annotate(self, n, v): self.v1.patch_node(n, {"metadata": {"annotations": {"fas/power": v}}})

    def pods_per_node(self):
        out = defaultdict(int)
        for p in self.v1.list_namespaced_pod(self.a.namespace, label_selector="app=fas-job").items:
            if p.status.phase in ("Pending", "Running"): out[p.spec.node_name] += 1
        return dict(out)

    def cleanup(self):
        self.v1.delete_collection_namespaced_pod(self.a.namespace, label_selector="app=fas-job")


# -------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("plan")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--apply", action="store_true")
    ap.add_argument("--cluster", default="fas", help="kind cluster name -> nodes <name>-worker, -worker2, ...")
    ap.add_argument("--nodes", nargs="+", help="explicit node names (override --cluster)")
    ap.add_argument("--namespace", default="default")
    ap.add_argument("--image", default="busybox:1.36")
    ap.add_argument("--cpu-scale", type=float, default=0.25, help="k8s CPUs per simulated core")
    ap.add_argument("--mem-unit-gib", type=float, default=4.0, help="GiB represented by normalised memory 1.0")
    ap.add_argument("--speedup", type=float, default=0.0, help="sim-seconds per real second (0 = no sleeping)")
    ap.add_argument("--max-events", type=int, default=0)
    ap.add_argument("--cleanup", action="store_true", help="delete all fas-job pods at the end")
    a = ap.parse_args()

    plan = load(a.plan)
    n = plan["n_nodes"]
    names = a.nodes or [f"{a.cluster}-worker" + ("" if i == 0 else str(i + 1)) for i in range(n)]
    assert len(names) == n, f"plan needs {n} node names, got {len(names)}"
    be = DryRun(a) if a.dry_run else Live(a)
    tr = Tracker(plan)
    gen = defaultdict(int)
    print(f"policy={plan['policy']} pods={len(plan['jobs'])} events={len(plan['events'])} nodes={names}")

    prev_t = 0.0
    for i, ev in enumerate(plan["events"]):
        if a.max_events and i >= a.max_events: break
        t, typ, args = ev[0], ev[1], ev[2:]
        if a.apply and a.speedup > 0 and t > prev_t:
            time.sleep((t - prev_t) / a.speedup)
        prev_t = t
        tr.apply(ev)
        if typ == "place":
            j, k = args; gen[j] = 0
            be.create(pod_manifest(tr.jobs[j], names[k], 0, a))
        elif typ == "migrate":
            j, s, d = args
            be.delete(f"fas-job-{j}-g{gen[j]}"); gen[j] += 1
            be.create(pod_manifest(tr.jobs[j], names[d], gen[j], a))
        elif typ == "finish":
            j, k = args; be.delete(f"fas-job-{j}-g{gen[j]}")
        elif typ == "drain":
            be.cordon(names[args[0]]); be.annotate(names[args[0]], "draining")
        elif typ == "off":
            be.cordon(names[args[0]]); be.annotate(names[args[0]], "off")
        elif typ == "wake":
            be.uncordon(names[args[0]]); be.annotate(names[args[0]], "on")

    print("\nplan-implied summary (power is MODELLED, not measured):")
    for k, v in tr.summary().items():
        print(f"  {k}: {v:.3f}" if isinstance(v, float) else f"  {k}: {v}")
    live = be.pods_per_node()
    if live is not None:
        exp = defaultdict(int)
        for j, k in tr.where.items(): exp[names[k]] += 1
        print("pods per node  expected:", dict(exp), " live:", live)
    if a.cleanup:
        be.cleanup()


if __name__ == "__main__":
    main()
