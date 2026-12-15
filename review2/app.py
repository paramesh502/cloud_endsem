"""
FAS-X Unified App — Flask backend.
Tab 1: Live Simulation (POST /api/simulate runs fasx Simulator on synthetic workload)
Tab 2: Research Results (reads pre-generated CSV/JSON files)
"""

import csv
import json
import math
import os
import sys

from flask import Flask, jsonify, render_template, request

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from fasx.config import SimConfig, policy_suite
from fasx.simulator import Simulator
from fasx.workload import make_synthetic

app = Flask(__name__)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _results_dir():
    """Return the preferred results directory (real data first, then synthetic)."""
    real = os.path.join(ROOT, "results_real")
    synt = os.path.join(ROOT, "results")
    if os.path.isfile(os.path.join(real, "main_raw.csv")):
        return real, "real"
    if os.path.isfile(os.path.join(synt, "main_raw.csv")):
        return synt, "synthetic"
    return None, None


def _read_csv(path):
    """Return list[dict] from a CSV, or [] if the file is missing."""
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            return list(csv.DictReader(fh))
    except FileNotFoundError:
        return []


def _safe_float(val):
    try:
        v = float(val)
        return None if (math.isnan(v) or math.isinf(v)) else v
    except (TypeError, ValueError):
        return None


def _downsample(lst, cap=500):
    """Thin a list to at most *cap* evenly-spaced items."""
    if len(lst) <= cap:
        return lst
    step = len(lst) / cap
    return [lst[int(i * step)] for i in range(cap)]


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html")


# ---------------------------------------------------------------------------
# POST /api/simulate  — Tab 1 live simulation
# ---------------------------------------------------------------------------

_SUITE = None  # lazily loaded

def _get_suite():
    global _SUITE
    if _SUITE is None:
        _SUITE = policy_suite()
    return _SUITE


@app.route("/api/simulate", methods=["POST"])
def api_simulate():
    try:
        body = request.get_json(silent=True) or {}
        policies_req = body.get("policies", ["FF", "FAS+C", "FAS-PMT"])
        sim_hours = float(body.get("sim_hours", 6.0))
        seed = int(body.get("seed", 1))

        suite = _get_suite()

        # Validate and cap policies
        valid = [p for p in policies_req if p in suite]
        if not valid:
            return jsonify({"error": "No valid policy names supplied. Use names from policy_suite()."}), 500
        valid = valid[:6]  # cap at 6

        cfg = SimConfig(n_nodes=48, sim_hours=sim_hours, seed=seed)
        wl = make_synthetic(cfg)

        metrics_out = {}
        for pname in valid:
            pol_cfg = suite[pname]
            sim = Simulator(cfg, wl, pol_cfg)
            result = sim.run()
            avg_active = result.get("avg_active_nodes", 0.0)
            metrics_out[pname] = {
                "energy_total_kwh": result.get("energy_total_kwh"),
                "migrations":       result.get("migrations"),
                "sla_violation_rate": result.get("sla_violation_rate"),
                "avg_active_nodes": avg_active,
                "mean_rfi":         result.get("mean_rfi"),
                "job_acceptance":   result.get("job_acceptance"),
                "nodes_freed":      round(48 - avg_active, 1),
            }

        return jsonify({
            "policies": valid,
            "metrics": metrics_out,
            "sim_hours": sim_hours,
            "n_jobs": wl.n_jobs,
        })

    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


# ---------------------------------------------------------------------------
# GET /api/results  — Tab 2 research results
# ---------------------------------------------------------------------------

@app.route("/api/results")
def api_results():
    rdir, source = _results_dir()
    if rdir is None:
        return jsonify({
            "error": "main_raw.csv not found — run `python run_experiments.py main` first.",
            "policies": [],
            "metrics": {},
            "source": "none",
        }), 200

    rows = _read_csv(os.path.join(rdir, "main_raw.csv"))
    # Only keep "main" experiment rows (tag == 'main') to avoid sweep rows
    main_rows = [r for r in rows if r.get("tag", "main") == "main"]
    if not main_rows:
        main_rows = rows  # fallback: use all rows

    # Aggregate: mean over seeds per policy
    agg = {}  # policy -> {col -> [values]}
    for r in main_rows:
        p = r.get("policy", "")
        if not p:
            continue
        if p not in agg:
            agg[p] = {}
        for col, raw in r.items():
            if col in ("policy", "tag", "seed", "source", "n_jobs"):
                continue
            v = _safe_float(raw)
            if v is not None:
                agg[p].setdefault(col, []).append(v)

    metrics = {}
    for p, cols in agg.items():
        metrics[p] = {col: sum(vals) / len(vals) for col, vals in cols.items()}

    return jsonify({
        "policies": sorted(metrics.keys()),
        "metrics": metrics,
        "source": source,
    })


@app.route("/api/timeseries")
def api_timeseries():
    rdir, _ = _results_dir()
    path = os.path.join(rdir, "timeseries.json") if rdir else None
    if not path or not os.path.isfile(path):
        return jsonify({"note": "timeseries.json not found", "data": {}})

    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except Exception as exc:
        return jsonify({"note": str(exc), "data": {}})

    # Downsample each per-policy list to cap of 500 points
    out = {}
    for policy, series in raw.items():
        out[policy] = {}
        for key, lst in series.items():
            if isinstance(lst, list):
                cleaned = [
                    (None if isinstance(v, float) and (math.isnan(v) or math.isinf(v)) else v)
                    for v in lst
                ]
                out[policy][key] = _downsample(cleaned, 500)
            else:
                out[policy][key] = lst

    return jsonify({"data": out})


@app.route("/api/forecast")
def api_forecast():
    rdir, _ = _results_dir()
    path = os.path.join(rdir, "forecast_accuracy.csv") if rdir else None
    if not path or not os.path.isfile(path):
        return jsonify({"note": "forecast_accuracy.csv not found", "rows": []})
    rows = _read_csv(path)
    return jsonify({"rows": rows})


@app.route("/api/sweeps")
def api_sweeps():
    rdir, _ = _results_dir()
    if rdir is None:
        return jsonify({"note": "results not found", "migcost": [], "thermal": []})
    migcost = _read_csv(os.path.join(rdir, "migcost_raw.csv"))
    thermal = _read_csv(os.path.join(rdir, "thermal_raw.csv"))
    return jsonify({"migcost": migcost, "thermal": thermal})


# ---------------------------------------------------------------------------
# Prometheus /metrics endpoint (plain text format, no external library)
# ---------------------------------------------------------------------------

_METRICS_COLS = [
    ("energy_total_kwh",   "fas_energy_kwh",          "gauge", "Total energy in kWh (mean over seeds)"),
    ("migrations",         "fas_migrations_total",    "gauge", "Total migrations (mean over seeds)"),
    ("sla_violation_rate", "fas_sla_violation_rate",  "gauge", "SLA violation rate 0-1 (mean over seeds)"),
    ("mean_rfi",           "fas_mean_rfi",            "gauge", "Mean RFI score (mean over seeds)"),
    ("avg_active_nodes",   "fas_avg_active_nodes",    "gauge", "Average active nodes (mean over seeds)"),
    ("mean_util_active",   "fas_mean_util_active",    "gauge", "Mean CPU utilisation on active nodes (mean over seeds)"),
]


def _build_metrics_text():
    rdir, _ = _results_dir()
    if rdir is None:
        return "# results not found — run python run_experiments.py main first\n"

    rows = _read_csv(os.path.join(rdir, "main_raw.csv"))

    synt_path = os.path.join(ROOT, "results", "main_raw.csv")
    if synt_path != os.path.join(rdir, "main_raw.csv") and os.path.isfile(synt_path):
        synt_rows = _read_csv(synt_path)
        real_policies = {r.get("policy") for r in rows}
        for r in synt_rows:
            if r.get("policy") not in real_policies:
                rows.append(r)

    main_rows = [r for r in rows if r.get("tag", "main") == "main"]
    if not main_rows:
        main_rows = rows

    agg = {}
    for r in main_rows:
        p = r.get("policy", "")
        if not p:
            continue
        if p not in agg:
            agg[p] = {}
        for col, raw in r.items():
            if col in ("policy", "tag", "seed", "source", "n_jobs"):
                continue
            v = _safe_float(raw)
            if v is not None:
                agg[p].setdefault(col, []).append(v)

    means = {p: {col: sum(vals) / len(vals) for col, vals in cols.items()}
             for p, cols in agg.items()}

    lines = []
    for csv_col, metric_name, metric_type, help_text in _METRICS_COLS:
        lines.append(f"# HELP {metric_name} {help_text}")
        lines.append(f"# TYPE {metric_name} {metric_type}")
        for policy, m in sorted(means.items()):
            if csv_col in m:
                val = m[csv_col]
                lines.append(f'{metric_name}{{policy="{policy}"}} {val}')
    return "\n".join(lines) + "\n"


@app.route("/metrics")
def metrics():
    body = _build_metrics_text()
    return body, 200, {"Content-Type": "text/plain; version=0.0.4; charset=utf-8"}


# ---------------------------------------------------------------------------

@app.route("/health")
def health():
    return {"status": "ok", "port": int(os.environ.get("FLASK_PORT", "5003"))}, 200


# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # macOS reserves 5000 (AirPlay) and 5001 (sometimes AirPlay too), so default to 5003
    # Bind to 0.0.0.0 so the app is reachable inside Docker/Kubernetes containers
    host = os.environ.get("FLASK_HOST", "0.0.0.0")
    port = int(os.environ.get("FLASK_PORT", "5003"))
    app.run(debug=False, host=host, port=port)
