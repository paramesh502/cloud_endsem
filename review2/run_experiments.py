#!/usr/bin/env python3
"""
run_experiments.py - reproduces every table and figure of the project.

  python run_experiments.py all                      # everything (~20-25 min, 1 core)
  python run_experiments.py main --seeds 1 2 3       # main comparison + ablation
  python run_experiments.py migcost | predictors | zsweep | stress | thermal | accuracy | k8s5
  python run_experiments.py main --trace-dir data/alibaba-trace-2017     # REAL Alibaba v2017

Design seed 100 was used for tuning (z, migrate-or-wait); all reported results use
other seeds.
"""
import argparse, json, os, sys, time, warnings
import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fasx.config import SimConfig, policy_suite, diagnostic_policies
from fasx.simulator import Simulator
from fasx.workload import (make_synthetic, make_small, load_alibaba, load_alibaba_small,
                           profile_real_data, paper_replication_stats, real_demand_series)
from fasx import predict

SUITE = policy_suite()
MAIN = ["FF", "BF", "DRF", "FAS", "FF+C", "BF+C", "FAS+C", "FAS-PMT"]
ABL = ["FAS+C", "FAS+P", "FAS+M", "FAS+T", "FAS+PM", "FAS+PT", "FAS+MT", "FAS-PMT"]
COLS = ["energy_total_kwh", "energy_it_kwh", "energy_cool_kwh", "energy_wake_kwh", "energy_mig_kwh",
        "pue", "avg_active_nodes", "migrations", "migrated_gb", "wakeups", "sla_violation_rate",
        "mean_rfi", "mean_stranded", "mean_util_active", "mean_supply_temp",
        "mean_max_inlet_rise", "job_acceptance"]


def get_workload(cfg, args, **kw):
    """Synthetic generator (default) or the REAL Alibaba v2017 trace (--trace-dir)."""
    if args.trace_dir:
        wl = load_alibaba(args.trace_dir, cfg, start_s=args.start_s, load_scale=args.load_scale)
        assert wl.source == "alibaba-v2017" and wl.meta, "real-trace run did not load the real trace"
        return wl
    return make_synthetic(cfg, **kw)


def base_cfg(args, seed, **over):
    return SimConfig(seed=seed, sim_hours=args.hours, n_nodes=args.nodes,
                     exact_departures=args.exact).derive(**over)


def run_policies(names, seeds, args, cfg_over=None, wl_kw=None, tag=""):
    rows = []
    if getattr(args, "policies", None):
        names = [n for n in names if n in args.policies]
    for sd in seeds:
        cfg = base_cfg(args, sd, **(cfg_over or {}))
        wl = get_workload(cfg, args, **(wl_kw or {}))
        if wl.meta:                                         # proof that the real trace was used
            json.dump(wl.meta, open(f"{args.out}/provenance_seed{sd}.json", "w"), indent=1)
        for n in names:
            t = time.time()
            r = Simulator(cfg, wl, SUITE[n]).run()
            r.update(seed=sd, tag=tag, n_jobs=wl.n_jobs, source=wl.source)
            rows.append(r)
            print(f"  [{tag or 'run'}] seed={sd} {n:8s} E={r['energy_total_kwh']:7.1f} kWh "
                  f"mig={r['migrations']:5d} sla={r['sla_violation_rate']*100:5.2f}% "
                  f"({time.time()-t:4.1f}s, {wl.n_jobs:,} jobs, {wl.source})", flush=True)
    return pd.DataFrame(rows)


def save(df, path, args):
    """Write raw results; with --append, merge with an existing file (resumable runs)."""
    if getattr(args, "append", False) and os.path.exists(path):
        old = pd.read_csv(path)
        key = [c for c in ["seed", "policy", "tag", "source"] if c in df.columns]
        df = pd.concat([old, df], ignore_index=True).drop_duplicates(subset=key, keep="last")
    df.to_csv(path, index=False)
    return df

def agg(df, by="policy"):
    g = df.groupby(by, sort=False)[COLS]
    m, s = g.mean(), g.std().fillna(0.0)
    return m, s


def md_table(df, order, base="FAS+C", cols=None):
    cols = cols or ["energy_total_kwh", "energy_cool_kwh", "migrations", "wakeups",
                    "sla_violation_rate", "avg_active_nodes", "mean_rfi", "mean_stranded"]
    m, s = agg(df)
    m, s = m.loc[[o for o in order if o in m.index]], s.loc[[o for o in order if o in s.index]]
    hdr = ["Policy", "Total kWh", "Cooling kWh", "kWh excl. migration", "dE vs " + base, "Migrations", "Wake-ups",
           "SLA viol %", "Active nodes", "RFI", "Stranded"]
    lines = ["| " + " | ".join(hdr) + " |", "|" + "---|" * len(hdr)]
    b = m.loc[base, "energy_total_kwh"] if base in m.index else np.nan
    for p in m.index:
        r, sd = m.loc[p], s.loc[p]
        lines.append("| {} | {:.1f} ± {:.1f} | {:.1f} | {:.1f} | {:+.1f}% | {:.0f} ± {:.0f} | {:.0f} | {:.2f} | {:.1f} | {:.3f} | {:.3f} |".format(
            p, r.energy_total_kwh, sd.energy_total_kwh, r.energy_cool_kwh, r.energy_total_kwh - r.energy_mig_kwh,
            100 * (r.energy_total_kwh / b - 1), r.migrations, sd.migrations, r.wakeups,
            100 * r.sla_violation_rate, r.avg_active_nodes, r.mean_rfi, r.mean_stranded))
    return "\n".join(lines)


# ------------------------------------------------------------------ experiments
def exp_main(args, out):
    print("== main comparison + ablation ==")
    df = run_policies(list(SUITE.keys()), args.seeds, args, tag="main")
    df = save(df, f"{out}/main_raw.csv", args)
    open(f"{out}/main_table.md", "w").write(
        "### Main comparison (mean ± std over seeds)\n\n" + md_table(df, MAIN) +
        "\n\n### Ablation of the three extensions\n\n" + md_table(df, ABL) + "\n")
    # time-series run for the figure (first seed)
    sd = args.seeds[0]
    cfg = base_cfg(args, sd)
    wl = get_workload(cfg, args)
    ts = {}
    for n in ["FAS+C", "FAS-PMT"]:
        sim = Simulator(cfg, wl, SUITE[n]); sim.run(); ts[n] = sim.series
    json.dump(ts, open(f"{out}/timeseries.json", "w"))
    return df


def exp_migcost(args, out):
    print("== migration-cost sweep ==")
    parts = []
    for sc in [1, 5, 25, 100]:
        d = run_policies(["FAS+C", "FAS+M", "FAS-PMT"], args.seeds[:3], args,
                         cfg_over={"mig_cost_scale": float(sc)}, tag=f"mig x{sc}")
        d["scale"] = sc
        parts.append(d)
    df = pd.concat(parts)
    df = save(df, f"{out}/migcost_raw.csv", args)
    return df


def exp_predictors(args, out):
    print("== predictor comparison inside the controller (FAS+P) ==")
    parts = []
    for pr in ["last", "ewma", "holt", "ar", "mlp"]:
        d = run_policies(["FAS+P"], args.seeds[:3], args, cfg_over={"predictor": pr}, tag=f"pred={pr}")
        d["predictor"] = pr
        parts.append(d)
    base = run_policies(["FAS+C"], args.seeds[:3], args, tag="paper")
    base["predictor"] = "none (FAS+C)"
    df = pd.concat(parts + [base])
    df = save(df, f"{out}/predictors_raw.csv", args)
    return df


def exp_zsweep(args, out):
    print("== forecast safety-margin sweep (FAS+P, AR) ==")
    parts = []
    for z in [0.0, 0.5, 1.0, 1.28, 2.0]:
        d = run_policies(["FAS+P"], args.seeds[:3], args, cfg_over={"forecast_z": z}, tag=f"z={z}")
        d["z"] = z
        parts.append(d)
    df = pd.concat(parts)
    df = save(df, f"{out}/zsweep_raw.csv", args)
    return df


def exp_stress(args, out):
    print("== flash-crowd stress test ==")
    if args.trace_dir:
        print("   skipped: flash crowds are injected synthetic surges (not part of the real trace)")
        return None
    df = run_policies(["FAS+C", "FAS+P", "FAS+PM", "FAS-PMT"], args.seeds[:3], args,
                      wl_kw={"flash": 3}, tag="flash")
    df = save(df, f"{out}/stress_raw.csv", args)
    return df


def exp_thermal(args, out):
    print("== thermal-model sensitivity ==")
    parts = []
    for rs in [0.25, 0.5, 1.0]:
        d = run_policies(["FAS+C", "FAS+T"], args.seeds[:3], args, cfg_over={"recirc_scale": rs}, tag=f"recirc={rs}")
        d["recirc_scale"] = rs
        parts.append(d)
    df = pd.concat(parts)
    df = save(df, f"{out}/thermal_raw.csv", args)
    return df


def exp_isolate(args, out):
    """Isolate prediction from consolidation — answers: does prediction alone
    explain the energy/SLA/migration change, or is it the smart consolidator?

    Four configurations chosen to form a 2×2 factorial:
        FAS        : prediction=Off, consolidation=None   (baseline)
        FAS+C      : prediction=Off, consolidation=Smart  (consolidation effect)
        FAS+Pred   : prediction=On,  consolidation=None   (prediction effect)
        FAS+PC     : prediction=On,  consolidation=Smart  (combined)

    FAS+PC == FAS+P with an explicit name. We run both so the main table
    is not affected.
    """
    print("== isolation: prediction vs consolidation (2x2 factorial) ==")
    policies = ["FAS", "FAS+C", "FAS+Pred", "FAS+PC"]
    df = run_policies(policies, args.seeds[:3], args, tag="isolate")
    df = save(df, f"{out}/isolate_raw.csv", args)
    # Print a readable summary
    cols = ["policy", "energy_total_kwh", "migrations", "sla_violation_rate",
            "mean_rfi", "avg_active_nodes"]
    g = df.groupby("policy")[["energy_total_kwh", "migrations",
                               "sla_violation_rate", "mean_rfi",
                               "avg_active_nodes"]].mean().round(3)
    g = g.loc[[p for p in policies if p in g.index]]
    print(g.to_string())
    return df


def exp_uwake(args, out):
    """Sweep u_wake threshold to show its effect on wakeups, migrations and SLA.

    Correction from peer review: a LOWER u_wake causes MORE frequent wakeups
    (node woken when forecast > u_wake × capacity — lower bar = easier to trigger).
    A HIGHER u_wake (e.g. 0.98) means the cluster must be nearly full before a
    cold node is proactively woken, reducing unnecessary wakeups at the cost of
    more SLA violations during bursts.
    """
    print("== u_wake sensitivity (correction: lower = more wakeups, not fewer) ==")
    parts = []
    for uw in [0.75, 0.80, 0.90, 0.95, 0.98]:
        d = run_policies(["FAS+P"], args.seeds[:3], args,
                         cfg_over={"u_wake": uw}, tag=f"uwake={uw}")
        d["u_wake"] = uw
        parts.append(d)
    df = pd.concat(parts)
    df = save(df, f"{out}/uwake_raw.csv", args)
    g = df.groupby("u_wake")[["wakeups", "migrations",
                               "sla_violation_rate", "energy_total_kwh"]].mean().round(3)
    print(g.to_string())
    print("Note: lower u_wake = more wakeups (threshold is easier to exceed)")
    return df


def exp_migenergy(args, out):
    """Migration energy sensitivity — sweep gamma_net_j_per_gb over physically
    plausible range.  2000 J/GB is an ASSUMPTION; real data centres report
    100–500 J/GB (network + storage overhead).  This sweep shows how sensitive
    the energy comparison is to that assumption.
    """
    print("== migration-energy sensitivity (gamma_net assumption) ==")
    parts = []
    for g in [100, 250, 500, 1000, 2000, 4000]:
        d = run_policies(["FAS+C", "FAS+P", "FAS+M", "FAS-PMT"], args.seeds[:3], args,
                         cfg_over={"gamma_net_j_per_gb": float(g)}, tag=f"gamma={g:g}")
        d["gamma_net_j_per_gb"] = g
        parts.append(d)
    df = pd.concat(parts)
    df = save(df, f"{out}/migenergy_raw.csv", args)
    g2 = df.groupby(["gamma_net_j_per_gb", "policy"])[
        ["energy_total_kwh", "energy_mig_kwh", "migrations"]].mean().round(3)
    print(g2.to_string())
    print("Note: at 2000 J/GB a 256 GB job migration costs ~512 kJ = 0.142 kWh each")
    return df


def exp_accuracy(args, out):
    print("== offline forecast accuracy ==")
    H = SimConfig().horizon_steps
    rows = []
    cfg = base_cfg(args, args.seeds[0])
    wl = get_workload(cfg, args)
    sim = Simulator(cfg, wl, SUITE["FAS+C"]); sim.run()
    series = {f"simulated cluster CPU demand ({wl.source})": np.array(sim.series["demand_c"])}
    if args.trace_dir:                                     # REAL series, independent of the simulator
        ds = real_demand_series(args.trace_dir)
        series["REAL batch CPU demand (batch_instance, 5-min)"] = ds["batch_cpu_cores"]
        series["REAL measured CPU util (server_usage)"] = ds["server_cpu_pct"]
        series["REAL measured MEM util (server_usage)"] = ds["server_mem_pct"]
    for sname, y in series.items():
        for n in ["last", "ewma", "holt", "ar", "mlp"]:
            r = predict.evaluate(y, n, H=H, start=min(48, len(y) // 3))
            r.update(predictor=n, series=sname, length=len(y))
            rows.append(r)
            print(f"   {sname[:48]:48s} {n:5s} MAPE1={r['mape_1']:5.2f}% MAPE{H}={r['mape_H']:5.2f}% cover90={r['coverage_90']:5.1f}%")
    df = pd.DataFrame(rows)
    df.to_csv(f"{out}/forecast_accuracy.csv", index=False)
    return df


def exp_paperstats(args, out):
    """Real-data profile of ALL six trace files + the paper's Sec. III-B/V-A statistics recomputed."""
    print("== real-data profile / paper replication ==")
    if not args.trace_dir:
        print("   skipped: needs --trace-dir")
        return None
    prof = profile_real_data(args.trace_dir)
    st = paper_replication_stats(args.trace_dir)
    prof["paper_replication"] = st
    json.dump(prof, open(f"{out}/real_data_profile.json", "w"), indent=1)
    oc = prof["online_containers"]
    md = ["### Paper statistics recomputed from the REAL files\n",
          "| Statistic | Paper | Real Alibaba v2017 files | Match |", "|---|---|---|---|",
          f"| usage entries | 187,962 | {st['usage_rows']:,} | ~yes (off by one) |",
          f"| machines with usage | 1,310 | {st['machines_with_usage']:,} | yes |",
          f"| p75 task CPU | 0.70 core | {st['task_p75_cpu_cores']:.2f} | yes |",
          f"| p75 task memory | 0.0085 | {st['task_p75_mem']:.5f} | yes |",
          f"| tasks fitting per machine | 23.33 | {st['tasks_fit_per_machine_mean']:.2f} | **no** |",
          f"| machines with RFI in 0.6-0.8 | 'most' | {st['rfi_share_between_0.6_and_0.8']*100:.1f}% (mean RFI {st['rfi_mean']:.2f}) | **no** |",
          "", "Not reproduced with: mean/median/max utilisation, memory capacity real or 1.0, leftovers normalised by own capacity or by "
          "the cluster maximum, nor with the Review-1 loader (41.2 tasks, mean RFI 0.31). The paper's exact normalisation is unknown.",
          "", f"Memory is the binding resource on {st['binding_resource_memory_share']*100:.1f}% of machines "
          f"(CPU-only fit {st['tasks_fit_cpu_only_mean']:.1f} tasks vs memory-only {st['tasks_fit_mem_only_mean']:.1f}).",
          "", "### Online-service containers (container_event.csv) - profiled, NOT scheduled\n",
          f"{oc['containers']:,} containers, {oc['created_at_t0']:,} created at t=0, events: {oc['events']} (no destroys). "
          f"Their requests sum to {oc['plan_cpu_share_of_cluster']*100:.0f}% of cluster CPU and {oc['plan_mem_share_of_cluster']*100:.0f}% of "
          "cluster memory, so they are pinned long-running services (batch runs on the slack); they cannot be consolidated/powered off."]
    open(f"{out}/paper_replication.md", "w").write("\n".join(md) + "\n")
    print("\n".join(md[:12]))
    return prof


def exp_netenergy(args, out):
    """Sensitivity to the ASSUMED network energy per migrated GB (it dominates migration energy)."""
    print("== network-energy-per-GB sensitivity ==")
    parts = []
    for g in [0.0, 500.0, 2000.0, 8000.0]:
        d = run_policies(["FF", "FAS+C", "FAS+M", "FAS-PMT"], args.seeds[:3], args,
                         cfg_over={"gamma_net_j_per_gb": g}, tag=f"gamma={g:g}")
        d["gamma"] = g
        parts.append(d)
    df = pd.concat(parts)
    df = save(df, f"{out}/netenergy_raw.csv", args)
    return df


def exp_scoreablation(args, out):
    """Which term of the paper's FAS score drives its behaviour? (diagnostic, not a new method)"""
    print("== FAS score-term ablation ==")
    diag = diagnostic_policies()
    rows = []
    for sd in args.seeds[:3]:
        cfg = base_cfg(args, sd)
        wl = get_workload(cfg, args)
        for n, pol in diag.items():
            r = Simulator(cfg, wl, pol).run()
            r.update(seed=sd, tag="scoreablation", n_jobs=wl.n_jobs, source=wl.source)
            rows.append(r)
            print(f"  seed={sd} {n:12s} E={r['energy_total_kwh']:7.1f} active={r['avg_active_nodes']:5.1f} "
                  f"rfi={r['mean_rfi']:.3f} strand={r['mean_stranded']:.3f} sla={r['sla_violation_rate']*100:.2f}%", flush=True)
    save(pd.DataFrame(rows), f"{out}/scoreablation_raw.csv", args)


def exp_k8s5(args, out):
    """5-node / 120-pod scenario mirroring the paper's Kubernetes test; writes the
    event plans consumed by k8s/replay.py."""
    print("== 5-node Kubernetes scenario (plan generation) ==")
    rows = []
    for name in ["FAS+C", "FAS-PMT"]:
        cfg = SimConfig(seed=args.seeds[0], n_nodes=5, nodes_per_rack=5, sim_hours=3.0,
                        rack_airflow_penalty=(1.0,), record_events=True,
                        min_on_steps=2, horizon_steps=6, idle_timeout_steps=1,
                        exact_departures=bool(args.trace_dir))
        wl = load_alibaba_small(args.trace_dir, cfg, 120) if args.trace_dir else make_small(cfg, 120)
        sim = Simulator(cfg, wl, SUITE[name])
        r = sim.run()
        rows.append(r)
        plan = {"policy": name, "dt": cfg.dt, "n_nodes": 5,
                "node_cpu": wl.node_cpu.tolist(), "node_mem": wl.node_mem.tolist(),
                "p_idle": sim.p_idle.tolist(), "p_max": sim.p_max.tolist(),
                "jobs": [{"id": int(i), "cpu": float(wl.cpu[i]), "mem": float(wl.mem[i]),
                          "arrival": float(wl.arrival[i]), "duration": float(wl.duration[i])}
                         for i in range(wl.n_jobs)],
                "events": [list(e) for e in sim.events]}
        plan["source"] = wl.source
        json.dump(plan, open(f"{out}/k8s5_plan_{name.replace('+', 'p').replace('-', '_')}.json", "w"))
        print(f"   {name}: pods={wl.n_jobs} energy={r['energy_total_kwh']:.2f} kWh "
              f"avg active nodes={r['avg_active_nodes']:.2f} migrations={r['migrations']} events={len(sim.events)}")
    pd.DataFrame(rows).to_csv(f"{out}/k8s5_summary.csv", index=False)


# ------------------------------------------------------------------------ plots
def make_plots(out, have):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({"font.size": 9, "axes.grid": True, "grid.alpha": 0.3})
    C = {"it": "#4c72b0", "cool": "#55a868", "wake": "#c44e52", "mig": "#8172b2"}

    if "main" in have:
        df = pd.read_csv(f"{out}/main_raw.csv")
        src = str(df["source"].iloc[0]) if "source" in df.columns else "synthetic"
        m, s = agg(df)
        fig, ax = plt.subplots(1, 3, figsize=(15, 4.2))
        order = [o for o in MAIN if o in m.index]
        x = np.arange(len(order))
        bot = np.zeros(len(order))
        for key, lab, col in [("energy_it_kwh", "IT", C["it"]), ("energy_cool_kwh", "Cooling", C["cool"]),
                              ("energy_wake_kwh", "Wake-up", C["wake"]), ("energy_mig_kwh", "Migration", C["mig"])]:
            v = m.loc[order, key].values
            ax[0].bar(x, v, bottom=bot, label=lab, color=col)
            bot += v
        ax[0].errorbar(x, bot, yerr=s.loc[order, "energy_total_kwh"].values, fmt="none", ecolor="k", capsize=3)
        ax[0].set_xticks(x); ax[0].set_xticklabels(order, rotation=45, ha="right")
        ax[0].set_ylabel("kWh per simulated run"); ax[0].set_title("Energy (IT + cooling + wake + migration)")
        ax[0].legend()
        ax[1].bar(x, m.loc[order, "migrations"], color=C["mig"])
        ax[1].set_xticks(x); ax[1].set_xticklabels(order, rotation=45, ha="right"); ax[1].set_title("Migrations")
        ax[2].bar(x, 100 * m.loc[order, "sla_violation_rate"], color=C["wake"])
        ax[2].set_xticks(x); ax[2].set_xticklabels(order, rotation=45, ha="right")
        ax[2].set_title("SLA violations (%)  [start delay > 30 s or downtime > 2 s]")
        plt.suptitle(f"Main comparison - workload: {src}", y=1.03)
        plt.tight_layout(); plt.savefig(f"{out}/fig1_main_comparison.png", dpi=150, bbox_inches="tight"); plt.close()

        order = [o for o in ABL if o in m.index]
        fig, ax = plt.subplots(1, 4, figsize=(17, 3.8))
        for a, (key, ttl, sc) in zip(ax, [("energy_total_kwh", "Total energy (kWh)", 1),
                                          ("energy_cool_kwh", "Cooling energy (kWh)", 1),
                                          ("migrations", "Migrations", 1),
                                          ("sla_violation_rate", "SLA violations (%)", 100)]):
            a.bar(order, m.loc[order, key] * sc, yerr=s.loc[order, key] * sc, capsize=3,
                  color=["#999" if o == "FAS+C" else "#4c72b0" if o != "FAS-PMT" else "#c44e52" for o in order])
            a.set_title(ttl); a.tick_params(axis="x", rotation=60)
        plt.suptitle(f"Ablation ({src}): paper FAS+C (grey) -> each extension -> full FAS-PMT (red)")
        plt.tight_layout(); plt.savefig(f"{out}/fig2_ablation.png", dpi=150); plt.close()

    if os.path.exists(f"{out}/timeseries.json"):
        ts = json.load(open(f"{out}/timeseries.json"))
        fig, ax = plt.subplots(2, 2, figsize=(13, 6.5), sharex=True)
        for n, c in [("FAS+C", "#888"), ("FAS-PMT", "#c44e52")]:
            t = ts[n]["t"]
            ax[0, 0].plot(t, ts[n]["active"], color=c, label=n)
            ax[0, 1].plot(t, np.array(ts[n]["p_it"]) / 1000, color=c, label=n)
            ax[1, 0].plot(t, ts[n]["t_sup"], color=c, label=n)
            ax[1, 1].plot(t, np.array(ts[n]["p_cool"]) / 1000, color=c, label=n)
        d = np.array(ts["FAS+C"]["demand_c"])
        a2 = ax[0, 0].twinx(); a2.plot(ts["FAS+C"]["t"], d, color="k", ls=":", lw=1); a2.set_ylabel("demand (cores)")
        ax[0, 0].set_title("Active nodes (dotted: CPU demand)"); ax[0, 1].set_title("IT power (kW)")
        ax[1, 0].set_title("CRAC supply temperature (°C)"); ax[1, 1].set_title("Cooling power (kW)")
        for a in ax[1]: a.set_xlabel("hour")
        ax[0, 0].legend()
        plt.tight_layout(); plt.savefig(f"{out}/fig3_timeseries.png", dpi=150); plt.close()

    if os.path.exists(f"{out}/migcost_raw.csv"):
        df = pd.read_csv(f"{out}/migcost_raw.csv")
        fig, ax = plt.subplots(1, 3, figsize=(13, 3.8))
        for p, c in [("FAS+C", "#888"), ("FAS+M", "#4c72b0"), ("FAS-PMT", "#c44e52")]:
            g = df[df.policy == p].groupby("scale")[["energy_total_kwh", "migrations", "sla_violation_rate"]].mean()
            ax[0].plot(g.index, g.energy_total_kwh, "o-", color=c, label=p)
            ax[1].plot(g.index, g.migrations, "o-", color=c, label=p)
            ax[2].plot(g.index, 100 * g.sla_violation_rate, "o-", color=c, label=p)
        for a, t in zip(ax, ["Total energy (kWh)", "Migrations", "SLA violations (%)"]):
            a.set_xscale("log"); a.set_xlabel("migration cost multiplier (x baseline)"); a.set_title(t)
        ax[0].legend()
        plt.suptitle("Is migration cost really 'negligible'? (cost multiplier sweep)")
        plt.tight_layout(); plt.savefig(f"{out}/fig4_migration_cost_sweep.png", dpi=150); plt.close()

    if os.path.exists(f"{out}/zsweep_raw.csv") and os.path.exists(f"{out}/predictors_raw.csv"):
        z = pd.read_csv(f"{out}/zsweep_raw.csv").groupby("z")[["energy_total_kwh", "sla_violation_rate"]].mean()
        pdf = pd.read_csv(f"{out}/predictors_raw.csv").groupby("predictor")[["energy_total_kwh", "sla_violation_rate", "wakeups"]].mean()
        fig, ax = plt.subplots(1, 2, figsize=(12, 4))
        ax[0].plot(100 * z.sla_violation_rate, z.energy_total_kwh, "o-")
        for zz, r in z.iterrows():
            ax[0].annotate(f"z={zz}", (100 * r.sla_violation_rate, r.energy_total_kwh), fontsize=8)
        ax[0].set_xlabel("SLA violations (%)"); ax[0].set_ylabel("total kWh")
        ax[0].set_title("Safety margin: energy vs SLA (FAS+P, AR)")
        ax[1].bar(pdf.index, pdf.energy_total_kwh, color="#4c72b0")
        ax[1].set_ylim(pdf.energy_total_kwh.min() * 0.97, pdf.energy_total_kwh.max() * 1.02)
        for i, (n, r) in enumerate(pdf.iterrows()):
            ax[1].text(i, r.energy_total_kwh, f"SLA {100*r.sla_violation_rate:.2f}%", ha="center", va="bottom", fontsize=8)
        ax[1].set_title("Predictor type (same margin z=0.5)"); ax[1].tick_params(axis="x", rotation=30)
        plt.tight_layout(); plt.savefig(f"{out}/fig5_predictors.png", dpi=150); plt.close()

    if os.path.exists(f"{out}/netenergy_raw.csv"):
        df = pd.read_csv(f"{out}/netenergy_raw.csv")
        g = df.groupby(["policy", "gamma"])["energy_total_kwh"].mean().unstack(0)
        fig, ax = plt.subplots(figsize=(6.5, 4))
        for pn, c in [("FF", "#555"), ("FAS+C", "#999"), ("FAS+M", "#4c72b0"), ("FAS-PMT", "#c44e52")]:
            if pn in g: ax.plot(g.index, g[pn], "o-", color=c, label=pn)
        ax.set_xlabel("assumed network energy per migrated GB (J/GB)"); ax.set_ylabel("total kWh")
        ax.set_title("Does the ranking depend on the migration-energy assumption?"); ax.legend()
        plt.tight_layout(); plt.savefig(f"{out}/fig8_network_energy_sensitivity.png", dpi=150); plt.close()

    if os.path.exists(f"{out}/thermal_raw.csv"):
        df = pd.read_csv(f"{out}/thermal_raw.csv")
        g = df.groupby(["recirc_scale", "policy"])[["energy_total_kwh", "energy_cool_kwh"]].mean().unstack()
        fig, ax = plt.subplots(1, 2, figsize=(10, 3.6))
        idx = np.arange(len(g)); w = 0.35
        for a, key, t in [(ax[0], "energy_total_kwh", "Total energy (kWh)"), (ax[1], "energy_cool_kwh", "Cooling energy (kWh)")]:
            a.bar(idx - w / 2, g[key]["FAS+C"], w, label="FAS+C", color="#888")
            a.bar(idx + w / 2, g[key]["FAS+T"], w, label="FAS+T", color="#55a868")
            a.set_xticks(idx); a.set_xticklabels([f"x{v}" for v in g.index]); a.set_title(t)
            a.set_xlabel("recirculation-matrix scale")
        ax[0].legend()
        plt.tight_layout(); plt.savefig(f"{out}/fig6_thermal_sensitivity.png", dpi=150); plt.close()

    if os.path.exists(f"{out}/stress_raw.csv"):
        m, s = agg(pd.read_csv(f"{out}/stress_raw.csv"))
        fig, ax = plt.subplots(1, 2, figsize=(9, 3.6))
        ax[0].bar(m.index, m.energy_total_kwh, color="#4c72b0"); ax[0].set_title("Total energy (kWh)")
        ax[1].bar(m.index, 100 * m.sla_violation_rate, color="#c44e52"); ax[1].set_title("SLA violations (%)")
        plt.suptitle("Flash-crowd stress test (3 x 4x arrival surges)")
        plt.tight_layout(); plt.savefig(f"{out}/fig7_flash_crowd.png", dpi=150); plt.close()


def write_extra_tables(out):
    txt = []
    if os.path.exists(f"{out}/migcost_raw.csv"):
        df = pd.read_csv(f"{out}/migcost_raw.csv")
        g = df.groupby(["scale", "policy"])[["energy_total_kwh", "migrations", "migrated_gb", "sla_violation_rate"]].mean()
        txt.append("### Migration-cost sweep\n\n" + g.round(3).to_markdown())
    if os.path.exists(f"{out}/zsweep_raw.csv"):
        g = pd.read_csv(f"{out}/zsweep_raw.csv").groupby("z")[["energy_total_kwh", "wakeups", "migrations", "sla_violation_rate"]].mean()
        txt.append("### Safety-margin (z) sweep\n\n" + g.round(3).to_markdown())
    if os.path.exists(f"{out}/predictors_raw.csv"):
        g = pd.read_csv(f"{out}/predictors_raw.csv").groupby("predictor", sort=False)[["energy_total_kwh", "wakeups", "migrations", "sla_violation_rate"]].mean()
        txt.append("### Predictor comparison (FAS+P, z=0.5)\n\n" + g.round(3).to_markdown())
    if os.path.exists(f"{out}/forecast_accuracy.csv"):
        txt.append("### Offline forecast accuracy (cluster CPU demand)\n\n" +
                   pd.read_csv(f"{out}/forecast_accuracy.csv").round(2).to_markdown(index=False))
    if os.path.exists(f"{out}/netenergy_raw.csv"):
        g = pd.read_csv(f"{out}/netenergy_raw.csv").groupby(["gamma", "policy"], sort=False)[
            ["energy_total_kwh", "energy_mig_kwh", "migrations", "migrated_gb", "sla_violation_rate"]].mean()
        txt.append("### Network-energy-per-GB sensitivity (assumption, default 2000 J/GB)\n\n" + g.round(3).to_markdown())
    if os.path.exists(f"{out}/scoreablation_raw.csv"):
        g = pd.read_csv(f"{out}/scoreablation_raw.csv").groupby("policy", sort=False)[
            ["energy_total_kwh", "avg_active_nodes", "mean_util_active", "mean_rfi", "mean_stranded", "sla_violation_rate"]].mean()
        txt.append("### FAS score-term ablation (diagnostic)\n\n" + g.round(3).to_markdown())
    if os.path.exists(f"{out}/stress_raw.csv"):
        txt.append("### Flash-crowd stress test\n\n" + md_table(pd.read_csv(f"{out}/stress_raw.csv"),
                   ["FAS+C", "FAS+P", "FAS+PM", "FAS-PMT"]))
    if os.path.exists(f"{out}/thermal_raw.csv"):
        g = pd.read_csv(f"{out}/thermal_raw.csv").groupby(["recirc_scale", "policy"])[["energy_total_kwh", "energy_cool_kwh", "pue", "mean_supply_temp"]].mean()
        txt.append("### Thermal-model sensitivity\n\n" + g.round(3).to_markdown())
    if os.path.exists(f"{out}/isolate_raw.csv"):
        g = pd.read_csv(f"{out}/isolate_raw.csv").groupby("policy")[
            ["energy_total_kwh", "migrations", "sla_violation_rate", "mean_rfi", "avg_active_nodes"]].mean()
        g = g.loc[[p for p in ["FAS", "FAS+C", "FAS+Pred", "FAS+PC"] if p in g.index]]
        txt.append(
            "### Isolation experiment: prediction vs consolidation (2×2 factorial)\n\n"
            "FAS+Pred = prediction only, no consolidation. FAS+PC = prediction + smart consolidation.\n\n"
            "This separates the SLA/energy/migration effects of the predictor from those of the smart consolidator.\n\n"
            + g.round(3).to_markdown())
    if os.path.exists(f"{out}/uwake_raw.csv"):
        g = pd.read_csv(f"{out}/uwake_raw.csv").groupby("u_wake")[
            ["wakeups", "migrations", "sla_violation_rate", "energy_total_kwh"]].mean()
        txt.append(
            "### u_wake sensitivity (correction: lower threshold = more wakeups)\n\n"
            "Condition: wake node if forecast > u_wake × capacity. "
            "Lower u_wake = easier to trigger = more proactive wakeups.\n\n"
            + g.round(3).to_markdown())
    if os.path.exists(f"{out}/migenergy_raw.csv"):
        g = pd.read_csv(f"{out}/migenergy_raw.csv").groupby(["gamma_net_j_per_gb", "policy"])[
            ["energy_total_kwh", "energy_mig_kwh", "migrations"]].mean()
        txt.append(
            "### Migration energy assumption sensitivity (gamma_net J/GB)\n\n"
            "Default 2000 J/GB is an ASSUMPTION. Real data centres: 100–500 J/GB. "
            "At 2000 J/GB a 256 GB migration costs ~0.142 kWh each.\n\n"
            + g.round(3).to_markdown())
    open(f"{out}/extra_tables.md", "w").write("\n\n".join(txt) + "\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", nargs="?", default="all",
                    choices=["all", "main", "migcost", "predictors", "zsweep", "stress", "thermal",
                             "accuracy", "k8s5", "paperstats", "scoreablation", "netenergy",
                             "isolate", "uwake", "migenergy", "plots"])
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    ap.add_argument("--hours", type=float, default=None, help="default: 24 (synthetic) / 15.5 (real trace)")
    ap.add_argument("--nodes", type=int, default=48)
    ap.add_argument("--out", default=None, help="default: results (synthetic) / results_real (real trace)")
    ap.add_argument("--append", action="store_true", help="merge into existing *_raw.csv (resumable)")
    ap.add_argument("--policies", type=str, nargs="+", default=None, help="space-separated list, e.g. --policies FF BF FAS+C FAS+SLA")
    ap.add_argument("--trace-dir", default=None, help="folder with the REAL Alibaba v2017 CSVs (default: synthetic)")
    ap.add_argument("--start-s", type=float, default=3600.0, help="real trace: window start (trace seconds)")
    ap.add_argument("--load-scale", type=float, default=1.0, help="real trace: x real per-machine load")
    ap.add_argument("--exact-departures", dest="exact", action="store_true", default=None,
                    help="release resources at exact job end (auto-on for the real trace)")
    ap.add_argument("--no-exact-departures", dest="exact", action="store_false")
    args = ap.parse_args()
    if args.hours is None:
        args.hours = 15.5 if args.trace_dir else 24.0
    if args.exact is None:
        args.exact = bool(args.trace_dir)
    if args.out is None:
        args.out = "results_real" if args.trace_dir else "results"
    out = args.out
    os.makedirs(out, exist_ok=True)
    allx = ["main", "scoreablation", "netenergy", "migcost", "predictors", "zsweep", "stress", "thermal",
            "accuracy", "k8s5", "isolate", "uwake", "migenergy"]
    if args.trace_dir:
        allx = ["paperstats"] + allx
    todo = allx if args.what == "all" else ([] if args.what == "plots" else [args.what])
    fn = {"main": exp_main, "migcost": exp_migcost, "predictors": exp_predictors, "zsweep": exp_zsweep,
          "stress": exp_stress, "thermal": exp_thermal, "accuracy": exp_accuracy, "k8s5": exp_k8s5,
          "paperstats": exp_paperstats, "scoreablation": exp_scoreablation, "netenergy": exp_netenergy,
          "isolate": exp_isolate, "uwake": exp_uwake, "migenergy": exp_migenergy}
    t0 = time.time()
    print(f"workload: {'REAL Alibaba v2017 from ' + args.trace_dir if args.trace_dir else 'SYNTHETIC generator'} | "
          f"hours={args.hours} nodes={args.nodes} exact_departures={args.exact} -> {out}/")
    for w in todo:
        fn[w](args, out)
    have = {f.split("_raw")[0] for f in os.listdir(out) if f.endswith("_raw.csv")}
    make_plots(out, have)
    write_extra_tables(out)
    print(f"done in {time.time()-t0:.0f}s -> {out}/")


if __name__ == "__main__":
    main()
