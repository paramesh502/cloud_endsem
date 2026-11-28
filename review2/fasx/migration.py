"""
migration.py  (Phase B - migration-aware)
-----------------------------------------
Live-migration (pre-copy / CRIU-style) cost model.  The paper assumes migration
overhead is "negligible" although FAS performs 2,475 migrations; here every
migration has an explicit time, downtime and energy cost.

    mem_GB     = mem_norm * mem_gb_per_unit
    t_mig      = mem_GB*8 / (bw_gbps*bw_eff) / (1 - dirty_ratio)  * mig_cost_scale
    downtime   = (base_downtime + downtime_per_gb * mem_GB)       * mig_cost_scale
    E_mig      = p_mig * t_mig  +  gamma_net * mem_GB
    cost_equiv = E_mig + lambda_downtime * downtime              (decision cost, J)

Net-benefit rule used by the controller (per node k to be drained):
    E_saved(k) = dP_total(k) * T_off(k) * dt
    E_cost(k)  = sum_j cost_equiv(j)  +  E_wake * [node expected to be re-woken within H]
    drain k  iff  E_saved(k) > E_cost(k)
"""
import numpy as np


def migration_cost(cfg, mem_norm):
    mem_norm = np.asarray(mem_norm, dtype=float)
    gb = mem_norm * cfg.mem_gb_per_unit
    t = gb * 8.0 / (cfg.bw_gbps * cfg.bw_eff) / (1.0 - cfg.dirty_ratio) * cfg.mig_cost_scale
    down = (cfg.base_downtime_s + cfg.downtime_per_gb_s * gb) * cfg.mig_cost_scale
    energy = cfg.p_mig_w * t + cfg.gamma_net_j_per_gb * gb
    cost = energy + cfg.lambda_downtime_j_per_s * down
    return {"gb": gb, "time": t, "downtime": down, "energy": energy, "cost": cost}
