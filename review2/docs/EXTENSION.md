# Extension design notes (for the report)

## 1. Simulator
Step dt = 300 s. Per step: departures -> (predictive) proactive wake -> arrivals/placement -> consolidation pass (every 2 steps)
-> drain completion + idle shutdown (all policies, 2-step timeout) -> accounting -> predictor update.
Node power (paper Eq. 1, scaled by cores): P = P_idle + (P_max-P_idle)*u, 200/400 W for a 64-core node; OFF = 0 W;
wake costs 250 W x 120 s and the first jobs wait for the boot (SLA).

## 2. Scores (paper Alg. 1) and ours
`Score_k(j) = RFI_after + w*(f_c+f_m) [+ alpha*HeatCost_k]`, w = 2.0 (short job) / 0.5 (long job), RFI = 1 - min(f_c,f_m)/max(f_c,f_m).
Stranded capacity (our extra metric): with reference task (0.70, 0.0085) fit k = floor(min(free_c/0.70, free_m/0.0085)) tasks; the
rest of the free CPU and memory is "stranded".

## 3. Predictive (Phase A)
Series: total CPU and memory of running jobs. Forecast mean m_h and std s*sqrt(h) (s = recent one-step residual std).
Upper bound U_h = m_h + z*std_h, z = 0.5 (chosen on a tuning seed; sweep in `results/extra_tables.md`).
* Drain node k only if U_h <= u_drain * C_remaining for the next `min_off_steps` = 3 steps.
* Keep an *idle* node on if the same test fails (stops wake/idle-off flapping).
* Proactive wake: if U_h > u_wake * C_on within 3 steps, boot nodes now so arriving jobs do not wait.
* u_drain = 0.90 < u_wake = 0.95 (dead-band).

## 4. Migration-aware (Phase B)
mem_GB = mem*256; t_mig = mem_GB*8/(10 Gbps*0.7)/(1-0.25); downtime = 0.2 s + 0.05 s/GB; E = 50 W*t_mig + 2000 J/GB;
decision cost = E + 1000 J/s * downtime.  Drain node k iff
`E_saved = dP_total * T_off * dt  >  sum_j cost(j) + E_wake*[re-wake expected within H]`, with H = 12 steps.
Migrate-or-wait: jobs ending within 900 s stay if idle-energy-while-waiting < their migration cost; a recently migrated job
that still runs long blocks the drain (ping-pong protection). Best-net node is drained first; budget 150 moves per pass.

## 5. Thermal (Phase C)
inlet_rise = D @ P (D: per-rack recirculation, top-of-rack and poor-airflow racks hotter);
T_supply = clip(27 - max(inlet_rise), 12, 24); COP(T) = 0.0068 T^2 + 0.0008 T + 0.458 (Moore et al., USENIX 2005 - verify);
P_cool = P_IT/COP. Placement adds alpha*HeatCost (increase of the worst inlet rise + 0.25*own rise, normalised by 5 C);
drain benefit includes the cooling power saved. `recirc_scale` = 0.5 was **calibrated so the paper's FAS+C has PUE ~1.35**; sensitivity in `fig6`.

## 6. Assumptions you must justify / cite (all marked ASSUMPTION in config.py)
boot time/power, migration bandwidth/dirty ratio/downtime/network energy, recirculation matrix, CRAC bounds, SLA thresholds,
node power scaling. The trace contains none of them.

## 7. Known limitations
Synthetic workload in the shipped results; thermal and migration models are synthetic; homogeneous 64-core nodes; no
network/storage contention; aggregate-demand forecasting only (no per-job prediction); 90 % bound under-covers (~68 %);
Kubernetes live path untested here.
