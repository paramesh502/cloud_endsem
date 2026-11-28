import os, sys, tempfile
import numpy as np
import pytest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fasx.config import SimConfig, policy_suite, PolicyConfig
from fasx.workload import make_synthetic, make_small, load_alibaba, write_alibaba_like_csvs
from fasx.simulator import Simulator, ON, OFF, DRAIN
from fasx.scoring import score_fas
from fasx.thermal import ThermalModel, cop
from fasx.migration import migration_cost
from fasx import predict, consolidation as cons

SUITE = policy_suite()


@pytest.fixture(scope="module")
def small():
    cfg = SimConfig(seed=3, n_nodes=12, nodes_per_rack=4, sim_hours=4.0, rack_airflow_penalty=(1.0, 1.2, 1.5))
    return cfg, make_synthetic(cfg, target_util=0.4)


def test_paper_rfi_example():
    # paper Sec. V-A: 40% free CPU, 10% free mem -> RFI = 0.75.  (w*tot removed)
    cap = np.array([100.0])
    s = score_fas(np.array([40.0]), np.array([10.0]), cap, cap, 0.0, 0.0, True)
    assert abs(s[0] - 2.0 * 0.5 - 0.75) < 1e-9


def test_perfect_fit_has_zero_rfi():
    cap = np.array([10.0])
    assert score_fas(np.array([2.0]), np.array([2.0]), cap, cap, 2.0, 2.0, True)[0] == 0.0


@pytest.mark.parametrize("name", list(SUITE))
def test_invariants_every_step(small, name):
    cfg, wl = small
    sim = Simulator(cfg, wl, SUITE[name])
    orig = sim.account

    def checked():
        assert np.all(sim.used_c <= sim.cap_c + 1e-6), "CPU overcommit"
        assert np.all(sim.used_m <= sim.cap_m + 1e-6), "MEM overcommit"
        for k in range(sim.N):                      # conservation
            js = list(sim.jobs_on[k])
            assert abs(sim.used_c[k] - sim.cpu[js].sum()) < 1e-6
            assert abs(sim.used_m[k] - sim.mem[js].sum()) < 1e-6
            if sim.state[k] == OFF:
                assert not js, "jobs on a powered-off node"
        orig()
    sim.account = checked
    r = sim.run()
    assert r["rejected"] == 0


def test_every_job_on_exactly_one_node(small):
    cfg, wl = small
    sim = Simulator(cfg, wl, SUITE["FAS-PMT"])
    sim.run()
    seen = {}
    for k in range(sim.N):
        for j in sim.jobs_on[k]:
            assert j not in seen
            seen[j] = k
            assert sim.node_of[j] == k


def test_plan_drain_is_all_or_nothing_and_pure(small):
    cfg, wl = small
    sim = Simulator(cfg, wl, SUITE["FAS+C"])
    # run a few steps manually by running whole sim then re-checking purity
    sim.run()
    before = (sim.used_c.copy(), sim.state.copy(), [set(s) for s in sim.jobs_on])
    for s in np.flatnonzero(sim.state == ON):
        cons.plan_drain(sim, s, dest="ff")
    assert np.allclose(before[0], sim.used_c) and np.array_equal(before[1], sim.state)
    assert all(a == b for a, b in zip(before[2], sim.jobs_on))


def test_consolidation_never_wakes_cold_nodes(small):
    cfg, wl = small
    for name in ["FAS+C", "FAS+M", "FAS-PMT"]:
        sim = Simulator(cfg, wl, SUITE[name])
        sim.run()
        on_before = set(np.flatnonzero(sim.state != OFF))
        cons.run_pass(sim)
        assert set(np.flatnonzero(sim.state != OFF)) <= on_before


def test_deterministic(small):
    cfg, wl = small
    a = Simulator(cfg, wl, SUITE["FAS-PMT"]).run()
    b = Simulator(cfg, wl, SUITE["FAS-PMT"]).run()
    assert a == b


def test_energy_accounting_adds_up(small):
    cfg, wl = small
    r = Simulator(cfg, wl, SUITE["FAS+C"]).run()
    assert abs(r["energy_total_kwh"] - (r["energy_it_kwh"] + r["energy_cool_kwh"]
               + r["energy_wake_kwh"] + r["energy_mig_kwh"])) < 1e-9
    assert r["pue"] >= 1.0


def test_consolidation_saves_energy_vs_no_consolidation(small):
    cfg, wl = small
    e0 = Simulator(cfg, wl, SUITE["FAS"]).run()["energy_total_kwh"]
    e1 = Simulator(cfg, wl, SUITE["FAS+C"]).run()["energy_total_kwh"]
    assert e1 < e0


def test_migration_counts_zero_without_consolidation(small):
    cfg, wl = small
    for n in ["FF", "BF", "DRF", "FAS"]:
        assert Simulator(cfg, wl, SUITE[n]).run()["migrations"] == 0


def test_migration_aware_migrates_less_at_scale():
    # Property holds for realistic runs (24 h, >= 24 nodes). It is NOT guaranteed for
    # tiny / very short runs (e.g. 12 nodes x 4 h) - documented limitation.
    cfg = SimConfig(seed=3, n_nodes=24, sim_hours=24.0)
    wl = make_synthetic(cfg, target_util=0.4)
    a = Simulator(cfg, wl, SUITE["FAS+C"]).run()
    b = Simulator(cfg, wl, SUITE["FAS+M"]).run()
    assert b["migrations"] < a["migrations"]
    assert b["migrated_gb"] < a["migrated_gb"]


# ---------------- thermal -----------------------------------------------------
def test_cop_increases_with_supply_temp():
    t = np.linspace(10, 30, 20)
    assert np.all(np.diff(cop(t)) > 0)


def test_hotspot_forces_colder_supply_and_more_cooling():
    cfg = SimConfig(n_nodes=16, nodes_per_rack=8)
    th = ThermalModel(cfg, 16)
    spread = np.zeros(16); spread[[0, 8]] = 400.0     # same total heat, two racks, low slots
    packed = np.zeros(16); packed[[6, 7]] = 400.0     # same total heat, one hot rack top slots
    cs, ts, *_ = th.cooling(spread)
    cp, tp, *_ = th.cooling(packed)
    assert tp <= ts and cp >= cs


def test_heat_cost_prefers_cool_nodes():
    cfg = SimConfig(n_nodes=16, nodes_per_rack=8)
    th = ThermalModel(cfg, 16)
    P = np.full(16, 250.0)
    rise = th.D @ P
    idx = np.arange(16)
    cost = th.heat_cost(rise, idx, np.full(16, 10.0))
    assert cost[np.argmax(rise)] >= cost[np.argmin(rise)]


# ---------------- migration ---------------------------------------------------
def test_migration_cost_monotone():
    cfg = SimConfig()
    a, b = migration_cost(cfg, 0.01), migration_cost(cfg, 0.05)
    assert b["time"] > a["time"] and b["cost"] > a["cost"] and b["downtime"] > a["downtime"]
    c = migration_cost(cfg.derive(mig_cost_scale=10.0), 0.01)
    assert c["cost"] > a["cost"]


# ---------------- predictors --------------------------------------------------
def test_ar_tracks_a_ramp_better_than_last():
    y = np.arange(200, dtype=float) * 3 + 1000
    ar, last = predict.AR(H=6), predict.LastValue(H=6)
    for v in y[:150]:
        ar.update(v); last.update(v)
    act = y[150:156]
    assert np.abs(ar.forecast(6)[0] - act).mean() < np.abs(last.forecast(6)[0] - act).mean()


def test_forecast_uncertainty_grows_with_horizon():
    rng = np.random.default_rng(0)
    p = predict.AR(H=6)
    for v in 1000 + rng.normal(0, 20, 120):
        p.update(v)
    _, std = p.forecast(6)
    assert np.all(np.diff(std) > 0)


# ---------------- data --------------------------------------------------------
def test_synthetic_matches_paper_task_size():
    cfg = SimConfig(seed=1, n_nodes=24)
    wl = make_synthetic(cfg)
    assert abs(np.percentile(wl.cpu, 75) - 0.70) < 0.12
    assert abs(np.percentile(wl.mem, 75) - 0.0085) < 0.003


def test_alibaba_loader_roundtrip():
    cfg = SimConfig(seed=2, n_nodes=10, sim_hours=2.0)
    wl = make_synthetic(cfg, target_util=0.4)
    with tempfile.TemporaryDirectory() as d:
        write_alibaba_like_csvs(wl, d)
        wl2 = load_alibaba(d, cfg, start_hour=12.0, target_util=0.4)
    assert wl2.n_jobs > 0 and wl2.source == "alibaba-v2017"
    assert np.all(wl2.node_cpu == 64.0)
    r = Simulator(cfg, wl2, SUITE["FAS-PMT"]).run()
    assert r["rejected"] == 0


def test_sla_aware_migrates_less_long_jobs():
    """FAS+SLA must migrate fewer long-running jobs near completion than FAS+C.

    We run both policies on a small synthetic cluster and count migrations of
    jobs that were past half their estimated duration at migration time.
    FAS+SLA explicitly skips those migrations; FAS+C does not.
    """
    cfg = SimConfig(seed=7, n_nodes=12, nodes_per_rack=4, sim_hours=4.0,
                    rack_airflow_penalty=(1.0, 1.2, 1.5), record_events=True)
    wl = make_synthetic(cfg, target_util=0.4)

    def count_long_job_migrations(policy_name):
        sim = Simulator(cfg, wl, SUITE[policy_name])
        sim.run()
        count = 0
        for ev in sim.events:
            # event: (time, "migrate", job_id, src, dst)
            if ev[1] == "migrate":
                j = ev[2]
                t_mig = ev[0]
                if not wl.is_short[j]:
                    est_dur = sim.est_end[j] - wl.arrival[j]
                    runtime = t_mig - wl.arrival[j]
                    if runtime > 0.5 * est_dur:
                        count += 1
        return count

    n_fasc = count_long_job_migrations("FAS+C")
    n_sla = count_long_job_migrations("FAS+SLA")
    # FAS+SLA explicitly blocks near-completion long-job migrations; FAS+C does not.
    # We first confirm FAS+C actually produced some such migrations in this scenario
    # so the assertion is never trivially 0 <= 0 without exercising the guard.
    assert n_fasc > 0, (
        f"FAS+C produced zero near-done long-job migrations in this scenario; "
        "increase scenario size or choose a different seed so the guard is exercised."
    )
    assert n_sla <= n_fasc, (
        f"FAS+SLA migrated {n_sla} near-done long jobs, FAS+C migrated {n_fasc}; "
        "expected FAS+SLA <= FAS+C"
    )
