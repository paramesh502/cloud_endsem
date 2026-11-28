"""
FAS-X Review 2 Dashboard — Flask backend.
Reads pre-generated result files only; never runs the simulator.
"""

import csv
import json
import math
import os

from flask import Flask, jsonify, render_template

ROOT = os.path.dirname(os.path.abspath(__file__))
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

if __name__ == "__main__":
    app.run(debug=True, port=5000)
