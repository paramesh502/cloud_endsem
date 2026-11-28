"""
simulator.py
------------
Time-stepped cluster simulator (dt = 5 min).  Replaces the Review-1 one-shot
snapshot: jobs now ARRIVE, RUN for their duration and DEPART, nodes can be
powered off/on, and every migration / wake-up / cooling joule is accounted.

Per step:
  1. departures                  2. (predictive) proactive wake-up
  3. arrivals -> placement       4. consolidation pass (policy dependent)
  5. drain completion + idle shutdown (ALL policies - fair baselines)
  6. energy / thermal / fragmentation accounting     7. predictor update

States: OFF(0) / ON(1) / DRAIN(2: no new jobs, powered off when empty).
"""
import heapq
import numpy as np

from .config import SimConfig, PolicyConfig
from .migration import migration_cost
from .predict import make_predictor, LastValue
from .scoring import SCORERS
from .thermal import ThermalModel, cop
from . import consolidation as cons

OFF, ON, DRAIN = 0, 1, 2


class Simulator:
    def __init__(self, cfg: SimConfig, wl, pol: PolicyConfig):
        self.cfg, self.wl, self.pol = cfg, wl, pol
        N = self.N = len(wl.node_cpu)
        J = self.J = wl.n_jobs
        self.cap_c, self.cap_m = wl.node_cpu.astype(float), wl.node_mem.astype(float)
        sc = self.cap_c / cfg.ref_cores
        self.p_idle = cfg.p_idle_ref * (0.3 + 0.7 * sc)
        self.p_max = cfg.p_max_ref * (0.3 + 0.7 * sc)

        # node state
        self.used_c = np.zeros(N)
        self.used_m = np.zeros(N)
        self.state = np.zeros(N, dtype=np.int8)
        self.ready_at = np.full(N, -1e18)
        self.on_since = np.full(N, -10 ** 6, dtype=int)
        self.idle_steps = np.zeros(N, dtype=int)
        self.grace_until = np.zeros(N, dtype=int)
        self.drain_start = np.zeros(N, dtype=int)
        self.jobs_on = [set() for _ in range(N)]

        # job state
        self.cpu, self.mem = wl.cpu, wl.mem
        self.short = wl.is_short
        self.node_of = np.full(J, -1, dtype=int)
        self.violated = np.zeros(J, dtype=bool)
        self.downtime = np.zeros(J)
        self.last_mig = np.full(J, -10 ** 6, dtype=int)
        rng = np.random.default_rng(cfg.seed + 777)
        # scheduler only knows a NOISY estimate of job end time
        self.est_end = wl.arrival + wl.duration * rng.lognormal(0.0, cfg.duration_noise, J)
        self.end_time = wl.arrival + wl.duration
        self.mig = migration_cost(cfg, wl.mem)
        self.heap = []

        self.th = ThermalModel(cfg, N)
        self.now = 0.0
        self.step = 0
        self.free_wake = False

        # predictors (cpu & mem demand of running jobs)
        H = cfg.horizon_steps
        if pol.predictive:
            self.pred_c = make_predictor(cfg.predictor, H)
            self.pred_m = make_predictor(cfg.predictor, H)
        else:
            self.pred_c, self.pred_m = LastValue(H), LastValue(H)

        # counters
        self.m = dict(migrations=0, migrated_gb=0.0, wakeups=0, poweroffs=0,
                      e_it=0.0, e_cool=0.0, e_wake=0.0, e_mig=0.0, rejected=0, placed=0)
        self.events = []
        self.series = {k: [] for k in ("t", "demand_c", "active", "p_it", "p_cool", "t_sup",
                                       "max_rise", "util", "fc_pred")}
        self.acc = dict(rfi=0.0, strand=0.0, util=0.0, cop=0.0, n=0, n_frag=0,
                        viol_steps=0, rise_sum=0.0)

    # ------------------------------------------------------------------ utils
    def log(self, *ev):
        if self.cfg.record_events:
            self.events.append((self.now,) + ev)

    def power_vec(self, used_c=None, state=None):
        uc = self.used_c if used_c is None else used_c
        st = self.state if state is None else state
        util = np.minimum(uc / self.cap_c, 1.0)
        return np.where(st != OFF, self.p_idle + (self.p_max - self.p_idle) * util, 0.0)

    def forecast(self, H=None):
        """Upper-bound demand forecast (cpu, mem). Reactive policies get a flat
        copy of the current demand (no uncertainty term)."""
        z = self.cfg.forecast_z if self.pol.predictive else 0.0
        mc, sc = self.pred_c.forecast(H)
        mm, sm = self.pred_m.forecast(H)
        return mc + z * sc, mm + z * sm

    # ------------------------------------------------------------ node control
    def wake(self, k, t=None, ready_now=False):
        t = self.now if t is None else t
        self.state[k] = ON
        self.on_since[k] = self.step
        self.idle_steps[k] = 0
        if self.free_wake:
            self.ready_at[k] = -1e18
        else:
            self.ready_at[k] = t if ready_now else t + self.cfg.boot_time_s
            self.m["wakeups"] += 1
            self.m["e_wake"] += self.cfg.p_boot_w * self.cfg.boot_time_s
        self.log("wake", int(k))

    def power_off(self, k):
        self.state[k] = OFF
        self.m["poweroffs"] += 1
        self.log("off", int(k))

    # --------------------------------------------------------------- placement
    def _heat_dP(self, idx, c, waking):
        dyn = (self.p_max[idx] - self.p_idle[idx]) * c / self.cap_c[idx]
        return dyn + (self.p_idle[idx] if waking else 0.0)

    def place_job(self, j):
        c, m = self.cpu[j], self.mem[j]
        t = max(self.wl.arrival[j], self.now)
        fc, fm = self.cap_c - self.used_c, self.cap_m - self.used_m
        feas = (fc >= c - 1e-12) & (fm >= m - 1e-12)
        on = self.state == ON
        cand = feas & on & (self.ready_at <= t)          # 1) nodes that are ready
        waking = False
        if not cand.any():
            cand = feas & on                             # 2) a booting node: the job waits
            if not cand.any():
                cand = feas & (self.state == OFF)        # 3) wake a cold node
                waking = True
                if not cand.any():
                    self.m["rejected"] += 1
                    return False
        idx = np.flatnonzero(cand)
        pl = self.pol.placement
        if pl == "ff":
            k = idx[0]
        else:
            s = SCORERS[pl](fc[idx], fm[idx], self.cap_c[idx], self.cap_m[idx], c, m, self.short[j])
            if self.pol.sla_aware and pl == "fas":
                s = SCORERS["fas_sla"](fc[idx], fm[idx], self.cap_c[idx], self.cap_m[idx],
                                       c, m, self.short[j],
                                       used_c=self.used_c[idx], used_m=self.used_m[idx])
            if self.pol.thermal:
                P = self.power_vec()
                rise = self.th.D @ P
                s = s + self.pol.alpha_thermal * self.th.heat_cost(rise, idx, self._heat_dP(idx, c, waking))
            k = idx[int(np.argmin(s))]
        if waking:
            self.wake(k, t)
        self.assign(j, k)
        delay = max(0.0, self.ready_at[k] - t)
        if delay > self.cfg.sla_start_delay_s:
            self.violated[j] = True
        return True

    def assign(self, j, k):
        self.used_c[k] += self.cpu[j]
        self.used_m[k] += self.mem[j]
        self.jobs_on[k].add(j)
        self.node_of[j] = k
        self.idle_steps[k] = 0
        self.m["placed"] += 1
        self.log("place", int(j), int(k))

    def move(self, j, src, dst):
        self.used_c[src] -= self.cpu[j]
        self.used_m[src] -= self.mem[j]
        self.jobs_on[src].discard(j)
        self.used_c[dst] += self.cpu[j]
        self.used_m[dst] += self.mem[j]
        self.jobs_on[dst].add(j)
        self.node_of[j] = dst
        self.idle_steps[dst] = 0
        self.last_mig[j] = self.step
        self.m["migrations"] += 1
        self.m["migrated_gb"] += float(self.mig["gb"][j])
        self.m["e_mig"] += float(self.mig["energy"][j])
        self.downtime[j] += float(self.mig["downtime"][j])
        if self.downtime[j] > self.cfg.sla_downtime_s:
            self.violated[j] = True
        self.log("migrate", int(j), int(src), int(dst))

    def commit_drain(self, s, moves, stay):
        for j, d in moves:
            self.move(j, s, d)
        if stay:
            self.state[s] = DRAIN
            self.drain_start[s] = self.step
            self.log("drain", int(s))
        else:
            self.power_off(s)

    # ------------------------------------------------------------ housekeeping
    def finish_drains_and_idle(self):
        cfg = self.cfg
        for k in np.flatnonzero(self.state == DRAIN):
            if not self.jobs_on[k]:
                self.power_off(k)
            elif self.step - self.drain_start[k] > cfg.drain_max_steps:
                self.state[k] = ON                       # give up the soft drain
        for k in np.flatnonzero(self.state == ON):
            if not self.jobs_on[k]:
                self.idle_steps[k] += 1
                if self.idle_steps[k] >= cfg.idle_timeout_steps and self.step >= self.grace_until[k]:
                    # predictive: keep an idle node if the forecast says it is needed soon
                    if self.pol.predictive and cons._t_off_pred(self, k) < cfg.min_off_steps:
                        continue
                    self.power_off(k)

    def proactive_wake(self):
        cfg = self.cfg
        L = cfg.wake_ahead_steps
        cu, mu = self.forecast(L)
        on = self.state == ON
        cap_c, cap_m = self.cap_c[on].sum(), self.cap_m[on].sum()
        off = np.flatnonzero(self.state == OFF)
        while off.size and (cu.max() > cfg.u_wake * cap_c or mu.max() > cfg.u_wake * cap_m):
            if self.pol.thermal:
                P = self.power_vec()
                rise = self.th.D @ P
                k = off[int(np.argmin(self.th.heat_cost(rise, off, self.p_idle[off])))]
            else:
                k = off[0]
            self.wake(k, self.now, ready_now=True)
            self.grace_until[k] = self.step + L + 1
            cap_c += self.cap_c[k]
            cap_m += self.cap_m[k]
            off = off[off != k]

    # -------------------------------------------------------------- accounting
    def account(self):
        cfg = self.cfg
        P = self.power_vec()
        p_cool, ts, rise, viol = self.th.cooling(P)
        self.m["e_it"] += P.sum() * cfg.dt
        self.m["e_cool"] += p_cool * cfg.dt
        a = self.acc
        act = self.state != OFF
        has = act & (self.used_c > 0)
        if has.any():
            fcn = np.maximum(self.cap_c - self.used_c, 0)[has]
            fmn = np.maximum(self.cap_m - self.used_m, 0)[has]
            cc, cm = self.cap_c[has], self.cap_m[has]
            fc, fm = fcn / cc, fmn / cm
            tot = fc + fm
            rfi = np.where(tot < 1e-9, 0.0, 1.0 - np.minimum(fc, fm) / (np.maximum(fc, fm) + 1e-12))
            k = np.floor(np.minimum(fcn / cfg.ref_cpu, fmn / cfg.ref_mem))
            sc_c, sc_m = fcn - k * cfg.ref_cpu, fmn - k * cfg.ref_mem
            strand = 0.5 * (sc_c / cc + sc_m / cm)
            a["rfi"] += rfi.mean()
            a["strand"] += strand.mean()
            a["util"] += (self.used_c[has] / cc).mean()
            a["n_frag"] += 1
        a["cop"] += cop(ts)
        a["n"] += 1
        a["viol_steps"] += int(viol)
        a["rise_sum"] += float(rise.max()) if rise.size else 0.0
        s = self.series
        s["t"].append(self.now / 3600.0)
        s["demand_c"].append(float(self.used_c.sum()))
        s["active"].append(int(act.sum()))
        s["p_it"].append(float(P.sum()))
        s["p_cool"].append(float(p_cool))
        s["t_sup"].append(ts)
        s["max_rise"].append(float(rise.max()) if rise.size else 0.0)
        s["util"].append(float(self.used_c[act].sum() / max(self.cap_c[act].sum(), 1e-9)))
        s["fc_pred"].append(float(self.pred_c.forecast(1)[0][0]) if self.pol.predictive else np.nan)

    def _depart_until(self, t):
        heap = self.heap
        while heap and heap[0][0] <= t:
            _, j = heapq.heappop(heap)
            k = self.node_of[j]
            self.used_c[k] -= self.cpu[j]
            self.used_m[k] -= self.mem[j]
            self.jobs_on[k].discard(j)
            self.log("finish", int(j), int(k))

    # --------------------------------------------------------------------- run
    def run(self):
        cfg, wl = self.cfg, self.wl
        n_steps = int(cfg.sim_hours * 3600 / cfg.dt)
        ptr = 0
        # steady-state start: warm jobs are already running, nodes already on
        self.free_wake = True
        while ptr < self.J and wl.warm[ptr]:
            if self.place_job(ptr):
                heapq.heappush(self.heap, (self.end_time[ptr], ptr))
            ptr += 1
        self.free_wake = False
        self.m["placed"] = 0

        for step in range(n_steps):
            self.step, self.now = step, step * cfg.dt
            self._depart_until(self.now)                             # 1. departures
            if self.pol.predictive and step > 0:                     # 2. proactive wake
                self.proactive_wake()
            while ptr < self.J and wl.arrival[ptr] < self.now + cfg.dt:  # 3. arrivals
                if cfg.exact_departures:                             #    free jobs that ended before this arrival
                    self._depart_until(wl.arrival[ptr])
                if self.place_job(ptr):
                    heapq.heappush(self.heap, (self.end_time[ptr], ptr))
                ptr += 1
            if cfg.exact_departures:
                self._depart_until(self.now + cfg.dt)                #    end-of-step state is exact
            if self.pol.consolidate != "none" and step % cfg.consolidate_every == 0:
                cons.run_pass(self)                                  # 4. consolidation
            self.finish_drains_and_idle()                            # 5.
            self.account()                                           # 6.
            self.pred_c.update(self.used_c.sum())                    # 7.
            self.pred_m.update(self.used_m.sum())
        return self.summary()

    def summary(self):
        m, a = self.m, self.acc
        J = max(self.J, 1)
        J_run = max(int((self.node_of >= 0).sum()), 1)
        kwh = 1.0 / 3.6e6
        e_it, e_cool = m["e_it"] * kwh, m["e_cool"] * kwh
        e_wake, e_mig = m["e_wake"] * kwh, m["e_mig"] * kwh
        n = max(a["n"], 1)
        nf = max(a["n_frag"], 1)
        s = self.series
        return {
            "policy": self.pol.name,
            "energy_it_kwh": e_it, "energy_cool_kwh": e_cool,
            "energy_wake_kwh": e_wake, "energy_mig_kwh": e_mig,
            "energy_total_kwh": e_it + e_cool + e_wake + e_mig,
            "pue": (e_it + e_cool + e_wake + e_mig) / max(e_it + e_wake + e_mig, 1e-12),
            "avg_active_nodes": float(np.mean(s["active"])),
            "migrations": m["migrations"], "migrated_gb": m["migrated_gb"],
            "migrations_per_job": m["migrations"] / J_run,
            "wakeups": m["wakeups"], "poweroffs": m["poweroffs"],
            "sla_violation_rate": float(self.violated.sum() / J_run),
            "rejected": m["rejected"], "jobs": int(J),
            "job_acceptance": 1.0 - m["rejected"] / J,
            "mean_rfi": a["rfi"] / nf, "mean_stranded": a["strand"] / nf,
            "mean_util_active": a["util"] / nf,
            "mean_cop": a["cop"] / n, "mean_max_inlet_rise": a["rise_sum"] / n,
            "thermal_violation_steps": a["viol_steps"],
            "mean_supply_temp": float(np.mean(s["t_sup"])),
        }
