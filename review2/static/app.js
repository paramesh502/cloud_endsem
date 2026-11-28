/**
 * FAS-X Review 2 Dashboard — frontend logic
 * Fetches all /api endpoints on load and renders Chart.js charts + tables.
 */

"use strict";

// ---------------------------------------------------------------------------
// Colour helpers
// ---------------------------------------------------------------------------
const FAS_BLUE   = "#0071e3";
const GRAY_DARK  = "#636366";
const GRAY_MID   = "#8e8e93";
const GRAY_LIGHT = "#aeaeb2";
const GRAY_PALE  = "#c7c7cc";

/** Policies that belong to the FAS family. */
const FAS_FAMILY = new Set([
  "FAS", "FAS+C", "FAS+P", "FAS+M", "FAS+T",
  "FAS+MT", "FAS+PM", "FAS+PT", "FAS-PMT",
]);

function policyColor(name) {
  return FAS_FAMILY.has(name) ? FAS_BLUE : GRAY_MID;
}

function policyColors(names) {
  return names.map(n => policyColor(n));
}

/** Slightly transparent version of a hex colour for the bar backgrounds. */
function hex2rgba(hex, alpha) {
  const r = parseInt(hex.slice(1, 3), 16);
  const g = parseInt(hex.slice(3, 5), 16);
  const b = parseInt(hex.slice(5, 7), 16);
  return `rgba(${r},${g},${b},${alpha})`;
}

// ---------------------------------------------------------------------------
// Chart defaults
// ---------------------------------------------------------------------------
Chart.defaults.font.family =
  '-apple-system, BlinkMacSystemFont, "SF Pro Text", "Helvetica Neue", sans-serif';
Chart.defaults.font.size = 12;
Chart.defaults.color = "#6e6e73";

function commonBarOptions(title) {
  return {
    responsive: true,
    animation: { duration: 700, easing: "easeOutQuart" },
    plugins: {
      legend: { display: false },
      title: { display: false },
      tooltip: { mode: "index", intersect: false },
    },
    scales: {
      x: {
        grid: { display: false },
        ticks: { maxRotation: 45, minRotation: 30, font: { size: 11 } },
      },
      y: {
        grid: { color: "rgba(0,0,0,0.05)", lineWidth: 1 },
        border: { dash: [4, 4] },
        ticks: { font: { size: 11 } },
        beginAtZero: true,
      },
    },
  };
}

function commonLineOptions() {
  return {
    responsive: true,
    animation: { duration: 700, easing: "easeOutQuart" },
    plugins: {
      legend: { position: "bottom", labels: { boxWidth: 12, padding: 16 } },
      tooltip: { mode: "index", intersect: false },
    },
    scales: {
      x: {
        grid: { color: "rgba(0,0,0,0.04)" },
        ticks: { maxTicksLimit: 10, font: { size: 11 } },
      },
      y: {
        grid: { color: "rgba(0,0,0,0.05)", lineWidth: 1 },
        border: { dash: [4, 4] },
        ticks: { font: { size: 11 } },
      },
    },
  };
}

// ---------------------------------------------------------------------------
// Utilities
// ---------------------------------------------------------------------------
function fmt2(v) {
  if (v == null) return "—";
  return Number(v).toLocaleString(undefined, { maximumFractionDigits: 2 });
}

function showError(msg) {
  const el = document.getElementById("error-msg");
  el.textContent = msg;
  el.style.display = "block";
}

function showPlaceholder(phId, msg) {
  const el = document.getElementById(phId);
  if (el) el.textContent = msg;
}

function activateCanvas(phId, canvasId) {
  const ph = document.getElementById(phId);
  const cv = document.getElementById(canvasId);
  if (ph) ph.style.display = "none";
  if (cv) cv.style.display = "block";
}

// ---------------------------------------------------------------------------
// Render: policy comparison bar charts
// ---------------------------------------------------------------------------
function renderComparisonCharts(data) {
  const { policies, metrics } = data;
  if (!policies || policies.length === 0) {
    showPlaceholder("ph-energy", "No data — run python run_experiments.py main");
    return;
  }

  // Sort: baselines first, then FAS family
  const sorted = [...policies].sort((a, b) => {
    const fa = FAS_FAMILY.has(a), fb = FAS_FAMILY.has(b);
    if (fa === fb) return a.localeCompare(b);
    return fa ? 1 : -1;
  });

  const bgColors = sorted.map(n => hex2rgba(policyColor(n), 0.75));
  const borderColors = policyColors(sorted);

  function barDataset(metric) {
    return {
      data: sorted.map(p => fmt2(metrics[p]?.[metric]) !== "—" ? Number(metrics[p]?.[metric]) : null),
      backgroundColor: bgColors,
      borderColor: borderColors,
      borderWidth: 1.5,
      borderRadius: 6,
      borderSkipped: false,
    };
  }

  const charts = [
    { canvasId: "chart-energy",     phId: "ph-energy",     metric: "energy_total_kwh" },
    { canvasId: "chart-migrations", phId: "ph-migrations",  metric: "migrations" },
    { canvasId: "chart-sla",        phId: "ph-sla",         metric: "sla_violation_rate" },
    { canvasId: "chart-rfi",        phId: "ph-rfi",         metric: "mean_rfi" },
  ];

  charts.forEach(({ canvasId, phId, metric }) => {
    const hasData = sorted.some(p => metrics[p]?.[metric] != null);
    if (!hasData) {
      showPlaceholder(phId, `Metric "${metric}" not in results`);
      return;
    }
    activateCanvas(phId, canvasId);
    const ctx = document.getElementById(canvasId);
    if (!ctx) return;
    new Chart(ctx, {
      type: "bar",
      data: { labels: sorted, datasets: [barDataset(metric)] },
      options: commonBarOptions(metric),
    });
  });
}

// ---------------------------------------------------------------------------
// Render: time-series line charts
// ---------------------------------------------------------------------------
function renderTimeseries(tsData) {
  const policies = Object.keys(tsData);
  if (policies.length === 0) {
    ["ph-ts-power", "ph-ts-util", "ph-ts-temp"].forEach(id =>
      showPlaceholder(id, "No timeseries data — run python run_experiments.py main")
    );
    return;
  }

  // Pick a small set of representative policies to keep charts readable
  const want = ["FAS-PMT", "FAS+C", "FF", "BF"];
  const plotPolicies = want.filter(p => tsData[p]).concat(
    policies.filter(p => !want.includes(p))
  ).slice(0, 4);

  // Line colour per policy (use policyColor, but vary shade for multiples)
  const lineColors = plotPolicies.map(p => policyColor(p));

  function makeDatasets(key) {
    return plotPolicies
      .filter(p => tsData[p]?.[key])
      .map((p, i) => {
        const col = lineColors[i] || GRAY_MID;
        return {
          label: p,
          data: tsData[p][key],
          borderColor: col,
          backgroundColor: hex2rgba(col, 0.1),
          borderWidth: 2,
          pointRadius: 0,
          tension: 0.3,
          fill: false,
        };
      });
  }

  const tAxis = plotPolicies[0] ? (tsData[plotPolicies[0]]?.t ?? []) : [];

  function buildLineChart(canvasId, phId, key) {
    const datasets = makeDatasets(key);
    if (datasets.length === 0) {
      showPlaceholder(phId, `Key "${key}" not in timeseries`);
      return;
    }
    activateCanvas(phId, canvasId);
    const ctx = document.getElementById(canvasId);
    if (!ctx) return;
    const opts = commonLineOptions();
    opts.scales.x.ticks.callback = function(_, idx) {
      const v = tAxis[idx];
      return v != null ? Number(v).toFixed(1) : "";
    };
    new Chart(ctx, {
      type: "line",
      data: { labels: tAxis.map(v => Number(v).toFixed(1)), datasets },
      options: opts,
    });
  }

  buildLineChart("chart-ts-power", "ph-ts-power", "p_it");
  buildLineChart("chart-ts-util",  "ph-ts-util",  "util");
  buildLineChart("chart-ts-temp",  "ph-ts-temp",  "t_sup");
}

// ---------------------------------------------------------------------------
// Render: forecast accuracy table
// ---------------------------------------------------------------------------
function renderForecastTable(rows) {
  if (!rows || rows.length === 0) {
    showPlaceholder("ph-forecast", "No data — run python run_experiments.py main");
    return;
  }
  const ph    = document.getElementById("ph-forecast");
  const table = document.getElementById("forecast-table");
  const tbody = document.getElementById("forecast-tbody");
  if (ph)    ph.style.display = "none";
  if (table) table.style.display = "table";

  tbody.innerHTML = rows.map(r => `
    <tr>
      <td><strong>${r.predictor ?? "—"}</strong></td>
      <td>${fmt2(r.mape_1)}</td>
      <td>${fmt2(r.mape_H)}</td>
      <td>${fmt2(r.coverage_90)}</td>
      <td>${r.n ?? "—"}</td>
      <td class="td-series">${r.series ?? "—"}</td>
    </tr>
  `).join("");
}

// ---------------------------------------------------------------------------
// Render: migration cost sweep
// ---------------------------------------------------------------------------
function renderMigcostChart(rows) {
  if (!rows || rows.length === 0) {
    showPlaceholder("ph-migcost", "No data — run python run_experiments.py main");
    return;
  }

  // group by policy, x = tag, y = energy_total_kwh
  const byPolicy = {};
  rows.forEach(r => {
    const p = r.policy;
    if (!byPolicy[p]) byPolicy[p] = [];
    byPolicy[p].push(r);
  });

  // Sort by tag label
  const tagOrder = ["mig x1", "mig x5", "mig x25", "mig x100"];
  const policies = Object.keys(byPolicy);
  const labels = [...new Set(rows.map(r => r.tag))].sort(
    (a, b) => tagOrder.indexOf(a) - tagOrder.indexOf(b)
  );

  const datasets = policies.map(p => {
    const color = policyColor(p);
    const dataMap = {};
    byPolicy[p].forEach(r => { dataMap[r.tag] = parseFloat(r.energy_total_kwh); });
    return {
      label: p,
      data: labels.map(t => dataMap[t] ?? null),
      borderColor: color,
      backgroundColor: hex2rgba(color, 0.1),
      borderWidth: 2,
      pointRadius: 4,
      tension: 0.3,
    };
  });

  activateCanvas("ph-migcost", "chart-migcost");
  const ctx = document.getElementById("chart-migcost");
  if (!ctx) return;
  const opts = commonLineOptions();
  new Chart(ctx, {
    type: "line",
    data: { labels, datasets },
    options: opts,
  });
}

// ---------------------------------------------------------------------------
// Render: thermal sensitivity
// ---------------------------------------------------------------------------
function renderThermalChart(rows) {
  if (!rows || rows.length === 0) {
    showPlaceholder("ph-thermal", "No data — run python run_experiments.py main");
    return;
  }

  const byPolicy = {};
  rows.forEach(r => {
    const p = r.policy;
    if (!byPolicy[p]) byPolicy[p] = [];
    byPolicy[p].push(r);
  });

  const tagOrder = ["recirc=0.25", "recirc=0.5", "recirc=1.0"];
  const policies = Object.keys(byPolicy);
  const labels = [...new Set(rows.map(r => r.tag))].sort(
    (a, b) => tagOrder.indexOf(a) - tagOrder.indexOf(b)
  );

  const datasets = policies.map(p => {
    const color = policyColor(p);
    const dataMap = {};
    byPolicy[p].forEach(r => { dataMap[r.tag] = parseFloat(r.energy_total_kwh); });
    return {
      label: p,
      data: labels.map(t => dataMap[t] ?? null),
      borderColor: color,
      backgroundColor: hex2rgba(color, 0.1),
      borderWidth: 2,
      pointRadius: 4,
      tension: 0.3,
    };
  });

  activateCanvas("ph-thermal", "chart-thermal");
  const ctx = document.getElementById("chart-thermal");
  if (!ctx) return;
  new Chart(ctx, {
    type: "line",
    data: { labels, datasets },
    options: commonLineOptions(),
  });
}

// ---------------------------------------------------------------------------
// Bootstrap — fetch all endpoints in parallel
// ---------------------------------------------------------------------------
async function loadAll() {
  const [resultsRes, tsRes, forecastRes, sweepsRes] = await Promise.allSettled([
    fetch("/api/results"),
    fetch("/api/timeseries"),
    fetch("/api/forecast"),
    fetch("/api/sweeps"),
  ]);

  // --- results ---
  if (resultsRes.status === "fulfilled" && resultsRes.value.ok) {
    try {
      const data = await resultsRes.value.json();
      if (data.error) {
        showError(data.error);
      } else {
        // Update source badge
        const badge = document.getElementById("source-badge");
        if (badge) {
          badge.textContent = data.source === "real" ? "Real Alibaba Trace" : "Synthetic Workload";
          badge.className = "source-badge " + (data.source === "real" ? "badge-real" : "badge-synthetic");
          badge.style.display = "inline-block";
        }
        const footerSrc = document.getElementById("footer-source");
        if (footerSrc) footerSrc.textContent = `Data source: ${data.source}`;
        renderComparisonCharts(data);
      }
    } catch (e) {
      showError("Failed to parse /api/results: " + e.message);
    }
  } else {
    showError("Could not load results from /api/results.");
  }

  // --- timeseries ---
  if (tsRes.status === "fulfilled" && tsRes.value.ok) {
    try {
      const tsJson = await tsRes.value.json();
      renderTimeseries(tsJson.data || {});
    } catch (e) {
      ["ph-ts-power", "ph-ts-util", "ph-ts-temp"].forEach(id =>
        showPlaceholder(id, "Failed to parse timeseries: " + e.message)
      );
    }
  }

  // --- forecast ---
  if (forecastRes.status === "fulfilled" && forecastRes.value.ok) {
    try {
      const fcJson = await forecastRes.value.json();
      renderForecastTable(fcJson.rows || []);
    } catch (e) {
      showPlaceholder("ph-forecast", "Failed to parse forecast data.");
    }
  }

  // --- sweeps ---
  if (sweepsRes.status === "fulfilled" && sweepsRes.value.ok) {
    try {
      const swJson = await sweepsRes.value.json();
      renderMigcostChart(swJson.migcost || []);
      renderThermalChart(swJson.thermal || []);
    } catch (e) {
      showPlaceholder("ph-migcost", "Failed to parse sweep data.");
      showPlaceholder("ph-thermal", "Failed to parse sweep data.");
    }
  }
}

document.addEventListener("DOMContentLoaded", loadAll);
