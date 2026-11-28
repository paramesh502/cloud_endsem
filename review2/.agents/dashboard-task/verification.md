# Verification Log — FAS-X Review 2 Dashboard

Date: 2025-06-27 (approx)
Commit: see git log on this branch

## Files changed

- `app.py` — complete rewrite: Flask backend reading pre-generated result CSVs/JSON only; no simulator in request path.
- `templates/index.html` — complete rebuild: hero with data-source badge, policy comparison charts, time-series charts, forecast accuracy table, migration cost sweep, thermal sensitivity, footer with source note.
- `static/app.js` — complete rebuild: fetches all `/api` endpoints on load, renders Chart.js charts and HTML table, FAS-family policies in `#0071e3`, baselines in grays, graceful error/empty-data handling with "run `python run_experiments.py main`" placeholders.
- `static/style.css` — kept existing Apple-minimal aesthetic, extended with `.main-content`, `.content-section`, `.charts-grid-1col` (1-column for tables/time-series), `.chart-placeholder`, `.source-badge` (real/synthetic variants), and `.table-card`/table styles.
- No changes to `fasx/`, `run_experiments.py`, `analyze.py`, `tests/`, or `review1/`.

## Verification commands and results

All run from `/Users/paramesh502/Documents/cloud_endsem_clean/review2` unless noted.

### 1. Syntax check

```
$ python3 -c "import app"
import OK
```

Result: PASS.

### 2. Start server & check /api/results

```
$ nohup python3 app.py > /tmp/fasx_dashboard.log 2>&1 &
 * Running on http://127.0.0.1:5000

$ curl http://127.0.0.1:5000/api/results
{
  "policies": ["BF", "BF+C", "DRF", "FAS", "FAS+C", ...14 total...],
  "source": "real",
  "metrics": { "FF": { "energy_total_kwh": ..., "migrations": 0, ... }, ... }
}
```

Result: PASS. JSON returned with all 14 policies, source = "real" (results_real preferred over results).

### 3. Root route

```
$ curl -o /dev/null -w "%{http_code}" http://127.0.0.1:5000/
200
```

Result: PASS.

### 3b. Additional endpoint checks (beyond required)

```
$ curl http://127.0.0.1:5000/api/timeseries
{ "data": { "FAS+C": { t, demand_c, active, p_it, p_cool, t_sup, max_rise, util, fc_pred }, "FAS-PMT": {...} } }
# downsampled to <=500 points per series

$ curl http://127.0.0.1:5000/api/forecast
{ "rows": [ {predictor: last, mape_1: 30.53, ...}, ... 20 rows total ] }

$ curl http://127.0.0.1:5000/api/sweeps
{ "migcost": [...24 rows...], "thermal": [...12 rows...] }
```

Result: PASS. All endpoints return valid JSON, no crashes.

### 4. Stop server

```
$ kill $(lsof -ti :5000)
Server stopped
```

Result: PASS. Server terminated cleanly.

### 5. Test suite

```
$ python3 -m pytest tests/ -q
................................sssssssssssss                            [100%]
32 passed, 13 skipped in 5.59s
```

Result: PASS. 32 passed, 13 skipped (real-data tests skipped when data path unavailable — matches the allowed "32 passed, 13 skipped" outcome). No test regressions.

## Notes

- `timeseries.json` is a dict keyed by policy (FAS+C, FAS-PMT), each containing 9 series arrays of length 186; downsampled to ≤500 points (no-op at this size) and NaN/Inf values converted to null for JSON safety.
- `main_raw.csv` (real) has 14 policies: FF, BF, DRF, FAS, FAS+C, FAS+P, FAS+M, FAS+T, FAS+MT, FAS+PM, FAS+PT, FAS-PMT, FF+C, BF+C. Aggregation averages numeric columns across seeds per policy.
- Migration cost sweep uses tags `mig x1`, `mig x5`, `mig x25`, `mig x100` (column `scale`); thermal uses `recirc=0.25`, `recirc=0.5`, `recirc=1.0` (column `recirc_scale`). Both chart energy_total_kwh vs the sweep parameter.
