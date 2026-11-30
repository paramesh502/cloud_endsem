"""
config.py
---------
All tunable parameters of the extended FAS simulator in one place.

Every constant that is an *assumption* (not taken from the base paper or the
Alibaba trace) is marked ASSUMPTION so it can be cited / justified / swept in
the report.
"""

from dataclasses import dataclass, replace
from typing import Dict


@dataclass
class SimConfig:
    # ---------------- cluster / time ------------------------------------
    n_nodes: int = 48
    nodes_per_rack: int = 8
    sim_hours: float = 24.0
    dt: float = 300.0                 # simulation step (s) = 5 min
    seed: int = 0

    # ---------------- IT power (paper Eq. 1, per-node scaled by cores) ---
    # 64-core node: P_idle = 200 W, P_max = 400 W (paper / Review-1 values)
    p_idle_ref: float = 200.0
    p_max_ref: float = 400.0
    ref_cores: float = 64.0
    p_boot_w: float = 250.0           # ASSUMPTION: power while booting
    boot_time_s: float = 120.0        # ASSUMPTION: OFF -> ready latency
    idle_timeout_steps: int = 2       # ALL policies power off empty nodes after this

    # ---------------- planning -------------------------------------------
    u_max: float = 0.90               # paper: target utilisation cap
    consolidate_every: int = 2        # steps between consolidation passes
    horizon_steps: int = 12           # H: prediction / benefit horizon (1 h)
    max_drains_per_pass: int = 6
    candidate_sources: int = 12
    min_on_steps: int = 6             # hysteresis: node must stay on >= this

    # ---------------- migration cost model (Phase B) ----------------------
    mem_gb_per_unit: float = 256.0    # ASSUMPTION: normalised mem 1.0 == 256 GB
    bw_gbps: float = 10.0             # ASSUMPTION: migration link
    bw_eff: float = 0.7               # ASSUMPTION: usable fraction
    dirty_ratio: float = 0.25         # ASSUMPTION: pre-copy dirty-page ratio
    base_downtime_s: float = 0.2      # ASSUMPTION: stop-and-copy base
    downtime_per_gb_s: float = 0.05   # ASSUMPTION
    p_mig_w: float = 50.0             # ASSUMPTION: extra power src+dst+NIC while migrating
    gamma_net_j_per_gb: float = 2000.0  # ASSUMPTION: network energy per GB moved
    lambda_downtime_j_per_s: float = 1000.0  # ASSUMPTION: energy-equivalent of 1 s downtime
    mig_cost_scale: float = 1.0       # sweep knob: >1 = slower / costlier migration
    soft_drain_s: float = 900.0       # jobs finishing within this are not migrated
    drain_max_steps: int = 8          # give up a soft drain after this long
    job_cooldown_steps: int = 6       # a migrated job is not moved again for this long
    max_moves_per_pass: int = 150     # migration budget per consolidation pass
    duration_noise: float = 0.30      # log-sd of job-duration estimate error

    # ---------------- SLA -----------------------------------------------
    sla_start_delay_s: float = 30.0   # job waiting longer than this = violation
    sla_downtime_s: float = 2.0       # cumulative migration downtime allowed

    # ---------------- thermal model (Phase C) ----------------------------
    t_inlet_max: float = 27.0         # ASHRAE recommended upper inlet limit (degC)
    t_sup_max: float = 24.0           # ASSUMPTION: CRAC supply upper bound
    t_sup_min: float = 12.0           # ASSUMPTION: CRAC supply lower bound
    recirc_scale: float = 0.5         # CALIBRATED so baseline FAS+C has PUE ~1.4 (typical enterprise DC)
    rack_airflow_penalty: tuple = (0.8, 0.9, 1.0, 1.0, 1.2, 1.5)  # ASSUMPTION
    thermal_ref_dt: float = 5.0       # degC used to normalise the thermal score term

    # ---------------- predictor (Phase A) --------------------------------
    predictor: str = "ar"             # last | ewma | holt | ar | mlp
    forecast_z: float = 0.5           # ~90 % one-sided upper bound
    wake_ahead_steps: int = 3         # proactive wake look-ahead
    u_wake: float = 0.95              # proactive wake threshold
    u_drain: float = 0.90             # predictive drain threshold (< u_wake: dead-band, avoids flapping)
    min_off_steps: int = 3            # predictive gate: node must stay off >= this

    # ---------------- reference task shape (paper: 75th pct) -----------
    ref_cpu: float = 0.70
    ref_mem: float = 0.0085

    # release resources at the exact job end time (needed for the real trace: median instance lasts 36 s << dt)
    exact_departures: bool = False

    record_events: bool = False       # log place/migrate/off events (for K8s replay)

    def derive(self, **kw) -> "SimConfig":
        return replace(self, **kw)


@dataclass(frozen=True)
class PolicyConfig:
    """
    placement   : ff | bf | drf | fas            (online placement rule)
    consolidate : none | greedy | smart          (smart = uses the 3 extensions)
    predictive / mig_aware / thermal : extension switches (smart only)
    sla_aware   : penalise crowded nodes for long jobs + skip near-completion migrations
    """
    name: str
    placement: str = "fas"
    consolidate: str = "none"
    predictive: bool = False
    mig_aware: bool = False
    thermal: bool = False
    alpha_thermal: float = 1.0        # weight of thermal term in placement score
    sla_aware: bool = False           # SLA-aware crowding penalty for long jobs


def policy_suite() -> Dict[str, PolicyConfig]:
    P = PolicyConfig
    suite = [
        # ---- baselines (all power off EMPTY nodes after idle timeout) ----
        P("FF", "ff"), P("BF", "bf"), P("DRF", "drf"), P("FAS", "fas"),
        # ---- with the base paper's greedy all-or-nothing consolidation ---
        P("FF+C", "ff", "greedy"), P("BF+C", "bf", "greedy"),
        P("FAS+C", "fas", "greedy"),                       # == base paper (fixed)
        # ---- our extensions (ablation lattice) ---------------------------
        P("FAS+P", "fas", "smart", predictive=True),
        P("FAS+M", "fas", "smart", mig_aware=True),
        P("FAS+T", "fas", "smart", thermal=True),
        P("FAS+PM", "fas", "smart", predictive=True, mig_aware=True),
        P("FAS+PT", "fas", "smart", predictive=True, thermal=True),
        P("FAS+MT", "fas", "smart", mig_aware=True, thermal=True),
        P("FAS-PMT", "fas", "smart", predictive=True, mig_aware=True, thermal=True),
        # SLA-aware extension: crowding penalty for long jobs + skip near-done migrations
        P("FAS+SLA", "fas", "smart", sla_aware=True),
        # ---- isolation experiment policies (prediction vs consolidation) --
        # FAS+Pred: prediction only, NO consolidation — isolates proactive wake effect
        P("FAS+Pred", "fas", "none", predictive=True),
        # FAS+PC: prediction + smart consolidation (same as FAS+P, explicit name for clarity)
        P("FAS+PC", "fas", "smart", predictive=True),
    ]
    return {p.name: p for p in suite}


def diagnostic_policies() -> Dict[str, PolicyConfig]:
    """Not part of the main comparison: explain WHY paper-FAS behaves as it does (see exp 'scoreablation')."""
    P = PolicyConfig
    return {p.name: p for p in [
        P("FAS", "fas"), P("FAS-noRFI", "fas_norfi"), P("FAS-RFIonly", "fas_rfionly"), P("FF", "ff"),
        P("FAS+C", "fas", "greedy"), P("FAS-noRFI+C", "fas_norfi", "greedy"),
    ]}
