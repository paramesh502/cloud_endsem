"""Tests on the REAL Alibaba v2017 trace. Skipped automatically if the files are not present
(set FASX_TRACE_DIR or put them in data/alibaba-trace-2017/)."""
import os, sys
import numpy as np
import pytest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from fasx.config import SimConfig, policy_suite
from fasx.workload import load_alibaba, load_alibaba_small, paper_replication_stats, make_synthetic
from fasx.simulator import Simulator, OFF

TRACE = os.environ.get("FASX_TRACE_DIR") or os.path.join(ROOT, "data", "alibaba-trace-2017")
needed = ["server_event.csv", "server_usage.csv", "batch_task.csv", "batch_instance.csv"]
pytestmark = pytest.mark.skipif(not all(os.path.exists(os.path.join(TRACE, f)) for f in needed),
                                reason="real Alibaba v2017 files not found")
SUITE = policy_suite()


@pytest.fixture(scope="module")
def real():
    cfg = SimConfig(seed=7, n_nodes=12, sim_hours=1.5, exact_departures=True)
    return cfg, load_alibaba(TRACE, cfg, start_s=3600.0, verbose=False)


def test_real_machines_and_provenance(real):
    cfg, wl = real
    assert wl.source == "alibaba-v2017" and wl.meta is not None
    assert wl.meta["machines_in_trace"] == 1313                       # real server_event.csv
    assert set(wl.node_cpu) == {64.0}                                 # every real machine has 64 cores
    assert set(np.round(wl.node_mem, 4)) <= {0.69, 1.0, 0.5748}      # real memory values
    assert wl.meta["files"]["batch_instance.csv"]["bytes"] > 5e8      # the big real file was read


def test_real_jobs_are_real_instances(real):
    cfg, wl = real
    assert wl.n_jobs > 1000 and wl.warm.sum() > 0
    assert np.all(wl.duration >= 1.0)
    assert np.median(wl.duration) < 120                               # real instances are short (median ~36 s)
    assert np.percentile(wl.cpu, 50) == 0.5                           # real plan_cpu = 50 -> 0.5 core
    assert np.all(np.diff(wl.arrival) >= 0)


def test_scaling_preserves_real_load(real):
    cfg, wl = real
    m = wl.meta
    # sampled replica must carry about the same per-machine load as the full real cluster (+-35 %: only 12 nodes)
    assert abs(m["sampled_cluster_batch_cpu_util"] / m["real_full_cluster_batch_cpu_util"] - 1) < 0.35
    assert abs(m["sampled_cluster_batch_mem_util"] / m["real_full_cluster_batch_mem_util"] - 1) < 0.35


def test_paper_p75_task_matches_real_file():
    st = paper_replication_stats(TRACE)
    assert abs(st["task_p75_cpu_cores"] - 0.70) < 1e-9
    assert abs(st["task_p75_mem"] - 0.0085) < 5e-4
    assert st["machines_with_usage"] == 1310 and 187000 < st["usage_rows"] < 188500


@pytest.mark.parametrize("name", ["FF", "BF", "DRF", "FAS", "FAS+C", "FAS-PMT"])
def test_all_policies_run_on_real_data(real, name):
    cfg, wl = real
    sim = Simulator(cfg, wl, SUITE[name])
    orig = sim.account

    def checked():
        assert np.all(sim.used_c <= sim.cap_c + 1e-6) and np.all(sim.used_m <= sim.cap_m + 1e-6)
        for k in np.flatnonzero(sim.state == OFF):
            assert not sim.jobs_on[k]
        orig()
    sim.account = checked
    r = sim.run()
    assert r["rejected"] == 0 and r["energy_total_kwh"] > 0


def test_real_run_is_deterministic(real):
    cfg, wl = real
    assert Simulator(cfg, wl, SUITE["FAS-PMT"]).run() == Simulator(cfg, wl, SUITE["FAS-PMT"]).run()


def test_synthetic_option_still_available():
    cfg = SimConfig(seed=1, n_nodes=8, sim_hours=2.0)
    wl = make_synthetic(cfg)
    assert wl.source == "synthetic" and wl.meta is None


def test_small_k8s_scenario_from_real_data():
    cfg = SimConfig(seed=1, n_nodes=5)
    wl = load_alibaba_small(TRACE, cfg, 120)
    assert wl.n_jobs == 120 and wl.source == "alibaba-v2017-small" and np.all(wl.duration >= 300)
