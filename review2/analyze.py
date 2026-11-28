#!/usr/bin/env python3
"""Paired per-seed comparison of every policy against the paper's FAS+C.
Each seed is a different workload, so paired differences (not raw std) are the
right way to read the results.   python analyze.py [results_dir]"""
import sys, pandas as pd
out = sys.argv[1] if len(sys.argv) > 1 else "results"
df = pd.read_csv(f"{out}/main_raw.csv")
base = df[df.policy == "FAS+C"].set_index("seed")
n = df.seed.nunique()
rows = []
for p in df.policy.unique():
    if p == "FAS+C":
        continue
    d = df[df.policy == p].set_index("seed")
    r = {"policy": p}
    for k, lab in [("energy_total_kwh", "Energy"), ("energy_cool_kwh", "Cooling"),
                   ("migrations", "Migrations"), ("wakeups", "Wake-ups"),
                   ("sla_violation_rate", "SLA viol.")]:
        rel = (d[k] / base[k].replace(0, float("nan")) - 1) * 100
        r[lab] = f"{rel.mean():+.1f}% ({int((rel < 0).sum())}/{n} seeds lower)"
    rows.append(r)
txt = (f"### Change vs the paper's FAS+C (paired, {n} seeds, negative = better)\n\n"
       + pd.DataFrame(rows).to_markdown(index=False) + "\n")
open(f"{out}/paired_vs_paper.md", "w").write(txt)
print(txt)


def compare(dir_syn="results", dir_real="results_real", out_path=None):
    """Side-by-side: how do the policies rank on the SYNTHETIC vs the REAL Alibaba workload?"""
    import numpy as np
    rows = []
    d = {}
    for lab, dd in (("synthetic", dir_syn), ("real", dir_real)):
        df = pd.read_csv(f"{dd}/main_raw.csv")
        d[lab] = df
    pols = [p for p in d["real"].policy.unique() if p in set(d["synthetic"].policy)]
    for p in pols:
        r = {"policy": p}
        for lab, df in d.items():
            m = df.groupby("policy")[["energy_total_kwh", "energy_mig_kwh", "migrations", "sla_violation_rate", "avg_active_nodes"]].mean()
            r[f"{lab} kWh"] = f"{m.loc[p, 'energy_total_kwh']:.1f}"
            r[f"{lab} kWh excl.mig"] = f"{m.loc[p, 'energy_total_kwh'] - m.loc[p, 'energy_mig_kwh']:.1f}"
            r[f"{lab} migr."] = f"{m.loc[p, 'migrations']:.0f}"
            r[f"{lab} SLA%"] = f"{m.loc[p, 'sla_violation_rate']*100:.2f}"
            r[f"{lab} nodes"] = f"{m.loc[p, 'avg_active_nodes']:.1f}"
        rows.append(r)
    txt = ("### Synthetic vs REAL Alibaba v2017 workload (mean over seeds; different cluster load, so compare RANKINGS, not absolute kWh)\n\n"
           + pd.DataFrame(rows).to_markdown(index=False) + "\n")
    if out_path:
        open(out_path, "w").write(txt)
    return txt


if len(sys.argv) > 2 and sys.argv[2] == "--compare":
    print(compare(out, sys.argv[3] if len(sys.argv) > 3 else "results_real",
                  out_path=f"{sys.argv[3] if len(sys.argv) > 3 else 'results_real'}/real_vs_synthetic.md"))
