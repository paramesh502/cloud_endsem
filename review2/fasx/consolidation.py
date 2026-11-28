"""
consolidation.py
----------------
Two consolidation controllers operating on a Simulator.

greedy (paper Algorithm 2, with the Review-1 bug fixed):
    sources by increasing utilisation; each source is drained ALL-OR-NOTHING with
    First-Fit onto OTHER ACTIVE nodes only (never wakes a cold node).  No cost
    check, no forecast, no thermal knowledge.

smart (our contribution, three independent switches):
    predictive : drain only if the forecast says demand stays low enough for the
                 node to remain off (>= min_off_steps); proactive wake-up.
    mig_aware  : drain node k only if  E_saved(k) > E_mig(k) + E_wake  (net benefit),
                 pick the best-net node first, soft-drain (leave jobs that finish
                 soon instead of migrating them), per-job cooldown and a
                 per-pass migration budget.
    thermal    : drain/placement scores include the hotspot cost, and the benefit
                 of a drain includes the cooling power actually saved by the
                 thermal model (hot nodes are worth more to switch off).
"""
import numpy as np

from .scoring import score_fas
from .config import SimConfig

OFF, ON, DRAIN = 0, 1, 2


# ---------------------------------------------------------------------------
def plan_drain(sim, s, dest="ff", soft=False):
    """Try to empty node s. Returns (moves, stay) or None if infeasible.
    No simulator state is modified (works on copies)."""
    cfg, pol = sim.cfg, sim.pol
    jobs = list(sim.jobs_on[s])
    if not jobs:
        return [], []
    dmask = sim.state == ON
    dmask[s] = False
    if not dmask.any():
        return None
    head_c = (1.0 - cfg.u_max) * sim.cap_c            # keep u_max headroom on destinations
    head_m = (1.0 - cfg.u_max) * sim.cap_m
    fc = (sim.cap_c - sim.used_c).copy()
    fm = (sim.cap_m - sim.used_m).copy()
    jobs.sort(key=lambda j: -(sim.cpu[j] / sim.cap_c[s] + sim.mem[j] / sim.cap_m[s]))  # big first
    use_heat = pol.thermal and dest == "fas"
    if use_heat:
        rise = sim.th.D @ sim.power_vec()

    # --- migrate-or-wait (migration-aware only) -------------------------------
    # Jobs that will finish soon can be left in place and the node powered off
    # when they end.  We wait only if the idle energy burned while waiting is
    # cheaper than migrating those jobs.  A job that was migrated recently AND
    # still has long to run blocks the drain (ping-pong protection).
    stay = []
    if soft or sim.pol.sla_aware:
        short = []
        for j in jobs:
            rem = sim.est_end[j] - sim.now
            if soft and rem <= cfg.soft_drain_s:
                short.append((j, rem))
            elif (sim.step - sim.last_mig[j]) < cfg.job_cooldown_steps:
                return None
        if soft and short:
            wait_j = sim.p_idle[s] * max(r for _, r in short)
            move_j = float(sum(sim.mig["cost"][j] for j, _ in short))
            if wait_j < move_j:
                stay = [j for j, _ in short]
        stay_set = set(stay)
        jobs = [j for j in jobs if j not in stay_set]

    # SLA-aware: long jobs past half their estimated duration must not be migrated
    if sim.pol.sla_aware:
        for j in list(jobs):
            if not sim.short[j]:
                est_dur = sim.est_end[j] - sim.wl.arrival[j]
                runtime = sim.now - sim.wl.arrival[j]
                if runtime > 0.5 * est_dur:
                    stay.append(j)
                    jobs = [jj for jj in jobs if jj != j]

    moves = []
    for j in jobs:
        c, m = sim.cpu[j], sim.mem[j]
        feas = dmask & (fc - c >= head_c) & (fm - m >= head_m)
        idx = np.flatnonzero(feas)
        if idx.size == 0:
            return None
        if dest == "ff":
            d = idx[0]
        else:
            sc = score_fas(fc[idx], fm[idx], sim.cap_c[idx], sim.cap_m[idx], c, m, sim.short[j])
            if use_heat:
                dP = (sim.p_max[idx] - sim.p_idle[idx]) * c / sim.cap_c[idx]
                sc = sc + pol.alpha_thermal * sim.th.heat_cost(rise, idx, dP)
            d = idx[int(np.argmin(sc))]
            if use_heat:
                rise = rise + sim.th.D[:, d] * ((sim.p_max[d] - sim.p_idle[d]) * c / sim.cap_c[d])
        fc[d] -= c
        fm[d] -= m
        moves.append((j, d))
    return moves, stay


# ---------------------------------------------------------------------------
def run_pass(sim):
    if sim.pol.consolidate == "greedy":
        _greedy(sim)
    elif sim.pol.consolidate == "smart":
        _smart(sim)


def _greedy(sim):
    for _ in range(3):
        srcs = [k for k in np.flatnonzero(sim.state == ON) if sim.jobs_on[k]]
        srcs.sort(key=lambda k: sim.used_c[k] / sim.cap_c[k])
        freed = 0
        for s in srcs:
            if sim.state[s] != ON or not sim.jobs_on[s]:
                continue
            plan = plan_drain(sim, s, dest="ff")
            if plan is not None:
                sim.commit_drain(s, plan[0], [])
                freed += 1
        if freed == 0:
            break


# ---------------------------------------------------------------------------
def _t_off_pred(sim, s):
    """Number of future steps (<= H) the node can stay off according to the forecast."""
    cfg = sim.cfg
    cu, mu = sim.forecast(cfg.horizon_steps)
    on = (sim.state == ON)
    on[s] = False
    cap_c, cap_m = sim.cap_c[on].sum(), sim.cap_m[on].sum()
    lim = cfg.u_drain if sim.pol.predictive else cfg.u_max
    ok = (cu <= lim * cap_c) & (mu <= lim * cap_m)
    bad = np.flatnonzero(~ok)
    return int(bad[0]) if bad.size else cfg.horizon_steps


def _evaluate(sim, s, moves, stay):
    """Return (accept, net_benefit_joules, info) for draining s with this plan."""
    cfg, pol = sim.cfg, sim.pol
    H = cfg.horizon_steps
    # young nodes are not drained when we have a notion of cost / future
    if (pol.predictive or pol.mig_aware) and (sim.step - sim.on_since[s] < cfg.min_on_steps):
        return False, -np.inf, {}
    uc2 = sim.used_c.copy()
    for j, d in moves:
        uc2[s] -= sim.cpu[j]
        uc2[d] += sim.cpu[j]
    st2 = sim.state.copy()
    st2[s] = OFF
    P0, P1 = sim.power_vec(), sim.power_vec(uc2, st2)
    dP = float(P0.sum() - P1.sum())
    if pol.thermal:                                       # controller knows the cooling model
        dP += sim.th.cooling_power(P0) - sim.th.cooling_power(P1)
    t_pred = _t_off_pred(sim, s)
    t_stay = 0
    if stay:
        t_stay = int(np.ceil(max(sim.est_end[j] - sim.now for j in stay) / cfg.dt))
    t_eff = max(0, t_pred - t_stay)
    if pol.mig_aware:
        e_mig = float(sum(sim.mig["cost"][j] for j, _ in moves))
        e_wake = cfg.p_boot_w * cfg.boot_time_s if t_pred < H else 0.0
        net = dP * t_eff * cfg.dt - e_mig - e_wake
        return (t_eff >= 1 and net > 0), net, {"dP": dP}
    if pol.predictive:
        return (t_pred >= cfg.min_off_steps), dP, {"dP": dP}
    return True, dP, {"dP": dP}


def _smart(sim):
    cfg, pol = sim.cfg, sim.pol
    budget = cfg.max_moves_per_pass if pol.mig_aware else 10 ** 9
    for _ in range(cfg.max_drains_per_pass):
        srcs = [k for k in np.flatnonzero(sim.state == ON) if sim.jobs_on[k]]
        srcs.sort(key=lambda k: sim.used_c[k] / sim.cap_c[k])
        best = None
        for s in srcs[:cfg.candidate_sources]:
            plan = plan_drain(sim, s, dest="fas", soft=pol.mig_aware)
            if plan is None:
                continue
            moves, stay = plan
            if len(moves) > budget:
                continue
            ok, net, _ = _evaluate(sim, s, moves, stay)
            if ok and (best is None or net > best[0]):
                best = (net, s, moves, stay)
        if best is None:
            break
        _, s, moves, stay = best
        budget -= len(moves)
        sim.commit_drain(s, moves, stay)
