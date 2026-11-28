"""
workload.py
-----------
Produces a `Workload` = (cluster node capacities) + (job stream with arrival
times, durations, CPU and memory demands).

Two sources:
  * make_synthetic()  - diurnal Poisson arrivals + lognormal sizes
                        (calibrated to the paper's 75th-percentile task:
                        0.70 core / 0.0085 normalised memory).
  * load_alibaba()    - REAL Alibaba cluster-trace-v2017 CSVs:
                        server_event.csv  -> node capacities
                        batch_task.csv    -> plan_cpu / plan_mem per task
                        batch_instance.csv-> real start/end time per instance
                        (arrival = start, duration = end - start)

Both return the same structure so every policy runs unchanged on either.
"""

from dataclasses import dataclass
from typing import Optional
import json
import os
import tempfile
import numpy as np
import pandas as pd

from .config import SimConfig


@dataclass
class Workload:
    arrival: np.ndarray       # seconds from sim start, sorted
    duration: np.ndarray      # seconds
    cpu: np.ndarray           # cores
    mem: np.ndarray           # normalised (1.0 = full node of reference size)
    is_short: np.ndarray      # bool, duration <= median (paper Sec. III-F)
    warm: np.ndarray          # bool, already running at t=0 (steady-state start)
    node_cpu: np.ndarray
    node_mem: np.ndarray
    source: str = "synthetic"
    meta: Optional[dict] = None          # provenance (real-trace runs record file sizes, counts, window...)

    @property
    def n_jobs(self) -> int:
        return len(self.arrival)


def _finalise(arrival, duration, cpu, mem, warm, node_cpu, node_mem, source, meta=None):
    # sort by arrival; on ties warm (already-running) jobs first (the simulator relies on that)
    order = np.lexsort((~warm, arrival))
    arrival, duration, cpu, mem, warm = (a[order] for a in (arrival, duration, cpu, mem, warm))
    is_short = duration <= np.median(duration)
    return Workload(arrival, duration, cpu, mem, is_short, warm,
                    node_cpu.astype(float), node_mem.astype(float), source, meta)


# ----------------------------------------------------------------------------
# synthetic
# ----------------------------------------------------------------------------
def _sample_jobs(rng, n):
    cpu = np.clip(rng.lognormal(np.log(0.44), 0.7, n), 0.05, 8.0)   # p75 ~ 0.70 core (paper)
    # memory-per-core ratio varies a lot -> CPU-heavy and memory-heavy jobs
    # (this variability is what creates CPU-memory fragmentation)
    ratio = rng.lognormal(np.log(0.0104), 0.6, n)                  # -> p75 mem ~ 0.0085 (paper)
    mem = np.clip(cpu * ratio, 0.0005, 0.25)
    dur = np.clip(rng.lognormal(np.log(1800.0), 1.0, n), 60.0, 8 * 3600.0)
    return cpu, mem, dur


def make_synthetic(cfg: SimConfig, target_util: float = 0.38, amplitude: float = 0.55,
                   n_bursts: int = 3, mean_batch_median: float = 6.0, flash: int = 0,
                   flash_factor: float = 4.0, seed=None) -> Workload:
    """
    Diurnal Poisson arrivals of *tasks*; each task launches a batch of instances
    (like Alibaba batch tasks with `instance_num` > 1) that share CPU/memory shape
    and have similar durations.  `flash` adds that many 10-minute flash crowds
    (arrival rate x flash_factor) - used only by the stress experiment.
    """
    rng = np.random.default_rng(cfg.seed if seed is None else seed)
    n = cfg.n_nodes
    node_cpu = np.full(n, 64.0)
    node_mem = rng.choice([1.0, 1.0, 1.0, 0.69], n)      # mild heterogeneity
    T = cfg.sim_hours * 3600.0
    warm_s = 3 * 3600.0                                   # pre-roll for steady state

    def sizes(k):
        return np.clip(np.round(rng.lognormal(np.log(mean_batch_median), 1.0, k)), 1, 300).astype(int)

    c, m, d = _sample_jobs(rng, 40000)
    mean_batch = sizes(40000).mean()
    lam_jobs = target_util * node_cpu.sum() / np.mean(c * d)   # mean JOBS / second
    lam0 = lam_jobs / mean_batch                               # mean TASKS / second
    lam_max = lam0 * (1 + amplitude) * 1.9 * (flash_factor / 1.8 if flash else 1.0)

    n_cand = rng.poisson(lam_max * (T + warm_s))
    t = np.sort(rng.uniform(-warm_s, T, n_cand))
    rate = lam0 * (1 + amplitude * np.sin(2 * np.pi * t / 86400.0 - np.pi / 2))
    for _ in range(n_bursts):                             # 30-min load bursts
        b0 = rng.uniform(0, T - 1800)
        rate = np.where((t >= b0) & (t < b0 + 1800), rate * 1.8, rate)
    for _ in range(flash):                                # 10-min flash crowds
        b0 = rng.uniform(3600, T - 1200)
        rate = np.where((t >= b0) & (t < b0 + 600), rate * flash_factor, rate)
    keep = rng.random(n_cand) < np.clip(rate / lam_max, 0, 1)
    t = t[keep]
    k = len(t)
    tc, tm, td = _sample_jobs(rng, k)
    sz = sizes(k)
    rep = np.repeat(np.arange(k), sz)
    arrival = t[rep] + rng.uniform(0, 20.0, len(rep))
    cpu, mem = tc[rep], tm[rep]
    dur = np.clip(td[rep] * rng.lognormal(0.0, 0.25, len(rep)), 60.0, 8 * 3600.0)

    end = arrival + dur
    alive = (end > 0) & (arrival < T)
    arrival, cpu, mem, dur, end = arrival[alive], cpu[alive], mem[alive], dur[alive], end[alive]
    warm = arrival < 0
    dur = np.where(warm, end, dur)                        # remaining duration
    arrival = np.where(warm, 0.0, arrival)
    return _finalise(arrival, dur, cpu, mem, warm, node_cpu, node_mem, "synthetic")


def make_small(cfg: SimConfig, n_jobs: int = 120, seed=None) -> Workload:
    """Small 5-node scenario that mirrors the paper's Kubernetes experiment
    (120 pods on 5 nodes)."""
    rng = np.random.default_rng(cfg.seed if seed is None else seed)
    n = cfg.n_nodes
    node_cpu = np.full(n, 16.0)
    node_mem = np.full(n, 1.0)
    T = cfg.sim_hours * 3600.0
    arrival = np.sort(rng.uniform(0, T * 0.6, n_jobs))
    cpu = np.clip(rng.lognormal(np.log(1.2), 0.5, n_jobs), 0.2, 6.0)
    mem = np.clip(cpu * rng.lognormal(np.log(0.04), 0.5, n_jobs), 0.005, 0.5)
    dur = np.clip(rng.lognormal(np.log(1500.0), 0.7, n_jobs), 300.0, T * 0.5)
    return _finalise(arrival, dur, cpu, mem, np.zeros(n_jobs, bool), node_cpu, node_mem, "small")


# ----------------------------------------------------------------------------
# real Alibaba v2017
# ----------------------------------------------------------------------------
# Real schemas (verified on the downloaded trace; no header rows):
#   server_event.csv   : ts, machine_id, event(add|softerror), detail, cpu(=64), mem(0.69|1.0|0.5748), disk
#   batch_task.csv     : create_ts, modify_ts, job_id, task_id, instance_num, status, plan_cpu(100=1 core), plan_mem
#                        (Waiting/Running tasks have EMPTY plan_cpu/plan_mem -> unusable, dropped)
#   batch_instance.csv : start, end, job_id, task_id, machine_id, status, seq_no, total_seq_no,
#                        real_cpu_max, real_cpu_avg, real_mem_max, real_mem_avg   (seconds; 16.1 M rows)
#   server_usage.csv   : ts, machine_id, cpu_util%, mem_util%, disk_util%, load1, load5, load15 (1310 machines, 5-min)
# container_event / container_usage describe the pinned ONLINE services; they are profiled but not scheduled
# (see docs/REAL_DATA.md).
_TASK_COLS = ["create", "modify", "job", "task", "n_inst", "status", "plan_cpu", "plan_mem"]
_INST_COLS = ["start", "end", "job", "task", "machine", "status", "seq", "tseq",
              "mcpu", "acpu", "mmem", "amem"]
_CACHE_VERSION = 1


def _sig(path):
    st = os.stat(path)
    return [int(st.st_size), int(st.st_mtime)]


def _cache_dir(data_dir):
    for d in (os.path.join(data_dir, ".fasx_cache"),
              os.path.join(tempfile.gettempdir(), "fasx_cache_" + str(abs(hash(os.path.abspath(data_dir))) % 10 ** 8))):
        try:
            os.makedirs(d, exist_ok=True)
            test = os.path.join(d, ".w")
            open(test, "w").close()
            os.remove(test)
            return d
        except OSError:
            continue
    return None


def load_machines(data_dir):
    """All machines of the real cluster (first 'add' event per machine)."""
    ev = pd.read_csv(os.path.join(data_dir, "server_event.csv"), header=None,
                     names=["ts", "machine", "etype", "detail", "cpu", "mem", "disk"],
                     dtype={"etype": str})
    ev = ev[ev["etype"].str.lower() == "add"].drop_duplicates("machine")
    ev = ev[(ev["cpu"] > 0) & (ev["mem"] > 0)].reset_index(drop=True)
    return ev


def load_instance_table(data_dir, use_cache=True, verbose=True):
    """
    Real batch instances joined with their task's resource request.
    Returns dict of arrays (sorted by start): start, end [s], cpu [cores], mem [normalised].
    Only Terminated instances with end > start and a valid plan_cpu/plan_mem are kept.
    Parsed once (~15 s) and cached as .npz.
    """
    f_task = os.path.join(data_dir, "batch_task.csv")
    f_inst = os.path.join(data_dir, "batch_instance.csv")
    sig = [_CACHE_VERSION, _sig(f_task), _sig(f_inst)]
    cdir = _cache_dir(data_dir) if use_cache else None
    cpath = os.path.join(cdir, "instances_v%d.npz" % _CACHE_VERSION) if cdir else None
    if cpath and os.path.exists(cpath):
        z = np.load(cpath, allow_pickle=False)
        if json.loads(str(z["sig"])) == sig:
            if verbose:
                print(f"[real] using cached instance table {cpath} ({len(z['start']):,} instances)")
            return {k: z[k] for k in ("start", "end", "cpu", "mem")} | {"stats": json.loads(str(z["stats"]))}
    if verbose:
        print(f"[real] parsing {f_inst} ... (one-off, cached afterwards)")
    task = pd.read_csv(f_task, header=None, names=_TASK_COLS,
                       usecols=["job", "task", "status", "plan_cpu", "plan_mem"])
    n_task = len(task)
    task = task.dropna(subset=["plan_cpu", "plan_mem"])
    task = task[(task["plan_cpu"] > 0) & (task["plan_mem"] > 0)].drop_duplicates(["job", "task"])
    task = task.assign(cpu=task["plan_cpu"] / 100.0)[["job", "task", "cpu", "plan_mem"]]
    parts, st = [], {"rows": 0, "terminated": 0, "bad_time": 0, "no_plan": 0}
    for ch in pd.read_csv(f_inst, header=None, names=_INST_COLS,
                          usecols=["start", "end", "job", "task", "status"], chunksize=2_000_000):
        st["rows"] += len(ch)
        ch = ch[ch["status"] == "Terminated"]
        st["terminated"] += len(ch)
        ok = ch["end"] > ch["start"]
        st["bad_time"] += int((~ok).sum())
        ch = ch[ok]
        m = ch.merge(task, on=["job", "task"], how="inner")
        st["no_plan"] += len(ch) - len(m)
        parts.append(m[["start", "end", "cpu", "plan_mem"]].astype(np.float32))
    df = pd.concat(parts, ignore_index=True).sort_values("start", kind="stable")
    out = {"start": df["start"].to_numpy(np.float32), "end": df["end"].to_numpy(np.float32),
           "cpu": df["cpu"].to_numpy(np.float32), "mem": df["plan_mem"].to_numpy(np.float32)}
    st.update(usable=int(len(df)), tasks_total=int(n_task), tasks_with_plan=int(len(task)))
    out["stats"] = st
    if cpath:
        np.savez(cpath, sig=json.dumps(sig), stats=json.dumps(st), **{k: out[k] for k in ("start", "end", "cpu", "mem")})
    if verbose:
        print(f"[real] {st['usable']:,} usable instances of {st['rows']:,} rows")
    return out


def load_alibaba(data_dir: str, cfg: SimConfig, start_s: float = 3600.0, hours=None,
                 load_scale: float = 1.0, target_util: Optional[float] = None,
                 start_hour: Optional[float] = None, seed=None, use_cache: bool = True,
                 verbose: bool = True) -> Workload:
    """
    Build a Workload from the REAL Alibaba cluster-trace-v2017.

      * nodes   : cfg.n_nodes machines sampled (seeded) from the 1313 real machines of server_event.csv
                  (real capacities: 64 cores, memory 0.69 / 1.0 / 0.5748 normalised)
      * jobs    : real batch instances of batch_instance.csv, arrival = real start time, duration = real
                  end - start, CPU/memory = the request (plan_cpu/plan_mem) of the instance's task
      * window  : [start_s, start_s + hours*3600) of trace time.  Instances already running at start_s
                  are 'warm' jobs (steady-state start, remaining real duration).
      * scaling : each instance is kept independently with probability
                      p = load_scale * n_nodes / n_real_machines
                  i.e. the simulated cluster is a 1/N-scale replica of the real one: per-machine load level
                  AND the real burst structure are preserved (independent thinning keeps start-time clustering).
                  If target_util is given, p is instead chosen to reach that offered CPU utilisation.
    The job -> machine assignment of the real trace is ignored: the schedulers decide placement.
    """
    if start_hour is not None:                      # backward-compatible alias
        start_s = start_hour * 3600.0
    rng = np.random.default_rng(cfg.seed if seed is None else seed)
    hours = cfg.sim_hours if hours is None else hours
    t0, t1 = float(start_s), float(start_s) + hours * 3600.0

    machines = load_machines(data_dir)
    n_real = len(machines)
    if n_real < cfg.n_nodes:
        raise ValueError(f"trace has only {n_real} machines, need {cfg.n_nodes}")
    pick = machines.sample(cfg.n_nodes, random_state=int(rng.integers(1 << 30)))
    node_cpu = pick["cpu"].to_numpy(float)
    node_mem = pick["mem"].to_numpy(float)

    tab = load_instance_table(data_dir, use_cache=use_cache, verbose=verbose)
    hi = int(np.searchsorted(tab["start"], t1, side="left"))          # start < t1 (table sorted by start)
    sel = tab["end"][:hi] > t0
    s = tab["start"][:hi][sel].astype(np.float64)
    e = tab["end"][:hi][sel].astype(np.float64)
    c = tab["cpu"][:hi][sel].astype(np.float64)
    m = tab["mem"][:hi][sel].astype(np.float64)
    n_window = len(s)

    # real offered batch load of the FULL cluster in this window (for the provenance / scaling check)
    ov = np.clip(np.minimum(e, t1) - np.maximum(s, t0), 0, None)
    cpu_sec_full = float((ov * c).sum())
    mem_sec_full = float((ov * m).sum())
    cap_c_full, cap_m_full = float(machines["cpu"].sum()), float(machines["mem"].sum())
    real_cpu_util = cpu_sec_full / (cap_c_full * (t1 - t0))
    real_mem_util = mem_sec_full / (cap_m_full * (t1 - t0))

    if target_util is not None:
        p = min(1.0, target_util * node_cpu.sum() * (t1 - t0) / max(cpu_sec_full, 1e-9))
    else:
        p = min(1.0, load_scale * cfg.n_nodes / n_real)
    keep = rng.random(n_window) < p
    s, e, c, m = s[keep], e[keep], c[keep], m[keep]

    fits = (c <= node_cpu.min()) & (m <= node_mem.min())                # must fit on every sampled node
    dropped_big = int((~fits).sum())
    s, e, c, m = s[fits], e[fits], c[fits], m[fits]

    warm = s < t0
    arrival = np.where(warm, 0.0, s - t0)
    duration = np.where(warm, e - t0, e - s)
    duration = np.maximum(duration, 1.0)

    ov2 = np.clip(np.minimum(e, t1) - np.maximum(s, t0), 0, None)
    meta = {
        "source": "alibaba-cluster-trace-v2017 (REAL)",
        "data_dir": os.path.abspath(data_dir),
        "files": {f: {"bytes": os.path.getsize(os.path.join(data_dir, f))} for f in
                  ("server_event.csv", "batch_task.csv", "batch_instance.csv")},
        "machines_in_trace": int(n_real), "machines_simulated": int(cfg.n_nodes),
        "machine_ids": [int(x) for x in pick["machine"].to_numpy()],
        "node_cpu_cores": sorted(set(node_cpu.tolist())), "node_mem_values": sorted(set(np.round(node_mem, 4).tolist())),
        "window_trace_seconds": [t0, t1], "window_hours": hours,
        "instance_table": tab["stats"],
        "instances_overlapping_window": int(n_window),
        "thinning_probability": float(p),
        "instances_after_thinning": int(len(s)), "dropped_too_large_for_node": dropped_big,
        "warm_start_instances": int(warm.sum()),
        "real_full_cluster_batch_cpu_util": real_cpu_util, "real_full_cluster_batch_mem_util": real_mem_util,
        "sampled_cluster_batch_cpu_util": float((ov2 * c).sum() / (node_cpu.sum() * (t1 - t0))),
        "sampled_cluster_batch_mem_util": float((ov2 * m).sum() / (node_mem.sum() * (t1 - t0))),
        "instance_cpu_p75": float(np.percentile(c, 75)) if len(c) else None,
        "instance_mem_p75": float(np.percentile(m, 75)) if len(m) else None,
        "duration_s_median": float(np.median(duration)) if len(duration) else None,
        "duration_s_p95": float(np.percentile(duration, 95)) if len(duration) else None,
    }
    if verbose:
        print(f"[real] {meta['instances_after_thinning']:,} instances (p={p:.4f}) on {cfg.n_nodes} real machines; "
              f"batch util full-cluster cpu {real_cpu_util*100:.1f}% mem {real_mem_util*100:.1f}% | "
              f"sampled cpu {meta['sampled_cluster_batch_cpu_util']*100:.1f}% mem {meta['sampled_cluster_batch_mem_util']*100:.1f}%")
    return _finalise(arrival, duration, c, m, warm, node_cpu, node_mem, "alibaba-v2017", meta)


def load_alibaba_small(data_dir: str, cfg: SimConfig, n_jobs: int = 120, min_duration_s: float = 300.0,
                       start_s: float = 3600.0, hours: float = 3.0, seed=None) -> Workload:
    """5-node / ~120-pod scenario for the Kubernetes validation, built from REAL instances:
    n_jobs real instances (duration >= min_duration_s so a pod lives long enough to observe) drawn
    uniformly from the window, with their real CPU/memory requests and real start times.
    Nodes: 16 cores with the real per-core memory ratio (0.69/64)."""
    rng = np.random.default_rng(cfg.seed if seed is None else seed)
    tab = load_instance_table(data_dir, verbose=False)
    t0, t1 = start_s, start_s + hours * 3600.0
    lo, hi = np.searchsorted(tab["start"], [t0, t1])
    s, e = tab["start"][lo:hi].astype(float), tab["end"][lo:hi].astype(float)
    c, m = tab["cpu"][lo:hi].astype(float), tab["mem"][lo:hi].astype(float)
    ok = (e - s >= min_duration_s) & (c <= 4.0)
    idx = np.flatnonzero(ok)
    idx = np.sort(rng.choice(idx, size=min(n_jobs, len(idx)), replace=False))
    n = cfg.n_nodes
    node_cpu = np.full(n, 16.0)
    node_mem = np.full(n, 0.69 * 16.0 / 64.0)
    meta = {"source": "alibaba-cluster-trace-v2017 (REAL, small K8s scenario)", "jobs": int(len(idx)),
            "min_duration_s": min_duration_s, "window_trace_seconds": [t0, t1]}
    return _finalise(s[idx] - t0, e[idx] - s[idx], c[idx], m[idx], np.zeros(len(idx), bool),
                     node_cpu, node_mem, "alibaba-v2017-small", meta)


def write_alibaba_like_csvs(wl: Workload, out_dir: str, n_extra_machines: int = 20) -> None:
    """Write a workload in the exact Alibaba v2017 CSV schema (used by the tests
    to validate load_alibaba without needing the real multi-GB files)."""
    os.makedirs(out_dir, exist_ok=True)
    n = len(wl.node_cpu) + n_extra_machines
    caps_c = np.r_[wl.node_cpu, np.full(n_extra_machines, 64.0)]
    caps_m = np.r_[wl.node_mem, np.full(n_extra_machines, 1.0)]
    pd.DataFrame({"t": 0, "m": range(1, n + 1), "e": "add", "d": "", "c": caps_c,
                  "mem": caps_m, "disk": 1.0}).to_csv(
        os.path.join(out_dir, "server_event.csv"), header=False, index=False)
    J = wl.n_jobs
    base = 12 * 3600.0
    pd.DataFrame({"create": 0, "modify": 0, "job": np.arange(J), "task": 1, "n": 1,
                  "status": "Terminated", "plan_cpu": wl.cpu * 100.0,
                  "plan_mem": wl.mem}).to_csv(os.path.join(out_dir, "batch_task.csv"),
                                              header=False, index=False)
    pd.DataFrame({"start": base + wl.arrival, "end": base + wl.arrival + wl.duration,
                  "job": np.arange(J), "task": 1, "machine": 1, "status": "Terminated",
                  "seq": 1, "tseq": 1, "mcpu": 0, "acpu": 0, "mmem": 0, "amem": 0}).to_csv(
        os.path.join(out_dir, "batch_instance.csv"), header=False, index=False)


# ----------------------------------------------------------------------------
# real-data analyses that use the OTHER trace files (server_usage, container_*)
# ----------------------------------------------------------------------------
def _count_lines(path):
    n = 0
    with open(path, "rb") as f:
        for _ in f:
            n += 1
    return n


def profile_real_data(data_dir):
    """Row counts and key facts of every trace file (written to the provenance record)."""
    prof = {"files": {}}
    for f in ("batch_instance.csv", "batch_task.csv", "container_event.csv", "container_usage.csv",
              "server_event.csv", "server_usage.csv"):
        p = os.path.join(data_dir, f)
        prof["files"][f] = {"bytes": os.path.getsize(p), "rows": _count_lines(p)}
    ev = load_machines(data_dir)
    prof["machines"] = {"count": int(len(ev)), "cpu_cores": sorted(set(ev["cpu"].tolist())),
                        "mem_values": {str(k): int(v) for k, v in ev["mem"].round(4).value_counts().items()}}
    su = pd.read_csv(os.path.join(data_dir, "server_usage.csv"), header=None,
                     names=["ts", "machine", "cpu", "mem", "disk", "l1", "l5", "l15"])
    prof["server_usage"] = {"rows": int(len(su)), "machines": int(su.machine.nunique()),
                            "ts_range_s": [int(su.ts.min()), int(su.ts.max())],
                            "mean_cpu_util_pct": float(su.cpu.mean()), "mean_mem_util_pct": float(su.mem.mean())}
    ce = pd.read_csv(os.path.join(data_dir, "container_event.csv"), header=None,
                     names=["ts", "event", "cid", "machine", "plan_cpu", "plan_mem", "plan_disk", "cpuset", "x"])
    cr = ce.drop_duplicates("cid")
    cap_c, cap_m = float(ev["cpu"].sum()), float(ev["mem"].sum())
    prof["online_containers"] = {
        "events": {k: int(v) for k, v in ce.event.value_counts().items()},
        "containers": int(ce.cid.nunique()), "created_at_t0": int((cr.ts == 0).sum()),
        "plan_cpu_sum_cores": float(cr.plan_cpu.sum()), "plan_cpu_share_of_cluster": float(cr.plan_cpu.sum() / cap_c),
        "plan_mem_sum": float(cr.plan_mem.sum()), "plan_mem_share_of_cluster": float(cr.plan_mem.sum() / cap_m),
        "note": "Create-only trace (no destroy events): long-running pinned online services whose requests sum to most of "
                "the cluster; batch runs on the slack. Not part of the scheduled job stream."}
    tab = load_instance_table(data_dir, verbose=False)
    prof["batch"] = tab["stats"]
    return prof


def paper_replication_stats(data_dir, ref_cpu=0.70, ref_mem=0.0085):
    """Paper Sec. III-B / V-A statistics recomputed from the REAL files:
    per-machine mean utilisation -> leftover -> RFI and how many reference tasks fit."""
    ev = load_machines(data_dir).set_index("machine")
    su = pd.read_csv(os.path.join(data_dir, "server_usage.csv"), header=None,
                     names=["ts", "machine", "cpu", "mem", "disk", "l1", "l5", "l15"])
    g = su.groupby("machine")[["cpu", "mem"]].mean().join(ev[["cpu", "mem"]], rsuffix="_cap", how="inner")
    cpu_left = g["cpu_cap"] * (1 - g["cpu"] / 100.0)
    mem_left = g["mem_cap"] * (1 - g["mem"] / 100.0)
    fc, fm = cpu_left / g["cpu_cap"], mem_left / g["mem_cap"]
    rfi = 1.0 - np.minimum(fc, fm) / np.maximum(np.maximum(fc, fm), 1e-12)
    fit = np.floor(np.minimum(cpu_left / ref_cpu, mem_left / ref_mem))
    bt = pd.read_csv(os.path.join(data_dir, "batch_task.csv"), header=None, names=_TASK_COLS).dropna(subset=["plan_cpu", "plan_mem"])
    return {
        "usage_rows": int(len(su)), "machines_with_usage": int(len(g)),
        "task_p75_cpu_cores": float(np.percentile(bt["plan_cpu"], 75) / 100.0),
        "task_p75_mem": float(np.percentile(bt["plan_mem"], 75)),
        "mean_machine_cpu_util_pct": float(g["cpu"].mean()), "mean_machine_mem_util_pct": float(g["mem"].mean()),
        "rfi_mean": float(rfi.mean()), "rfi_median": float(rfi.median()),
        "rfi_share_between_0.6_and_0.8": float(((rfi >= 0.6) & (rfi <= 0.8)).mean()),
        "tasks_fit_per_machine_mean": float(fit.mean()),
        "tasks_fit_cpu_only_mean": float(np.floor(cpu_left / ref_cpu).mean()),
        "tasks_fit_mem_only_mean": float(np.floor(mem_left / ref_mem).mean()),
        "binding_resource_memory_share": float((mem_left / ref_mem < cpu_left / ref_cpu).mean()),
    }


def real_demand_series(data_dir, step=300.0):
    """REAL aggregate demand series used to validate the forecasters (independent of the simulator):
       batch_cpu_cores : cluster-wide CPU requested by concurrently running batch instances (batch_instance+task)
       server_cpu_pct / server_mem_pct : measured mean machine utilisation (server_usage.csv)"""
    tab = load_instance_table(data_dir, verbose=False)
    s, e, c = tab["start"].astype(float), tab["end"].astype(float), tab["cpu"].astype(float)
    G = np.arange(0.0, 60000.0, step)
    so = np.argsort(s); eo = np.argsort(e)
    cs = np.concatenate([[0.0], np.cumsum(c[so])]); ce_ = np.concatenate([[0.0], np.cumsum(c[eo])])
    dem = cs[np.searchsorted(s[so], G, side="right")] - ce_[np.searchsorted(e[eo], G, side="right")]
    su = pd.read_csv(os.path.join(data_dir, "server_usage.csv"), header=None,
                     names=["ts", "machine", "cpu", "mem", "disk", "l1", "l5", "l15"])
    m = su.groupby("ts")[["cpu", "mem"]].mean().sort_index()
    return {"batch_cpu_cores": dem, "server_cpu_pct": m["cpu"].to_numpy(), "server_mem_pct": m["mem"].to_numpy()}
