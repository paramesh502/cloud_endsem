"""
thermal.py  (Phase C - thermal-aware)
-------------------------------------
Data-centre thermal + cooling model.  The Alibaba trace has NO temperature data,
so this is a MODEL with documented assumptions (see docs/EXTENSION.md).

1. Heat recirculation (standard "cross-interference" formulation):
       inlet_rise = D @ P            (degC)      P = per-node IT power vector (W)
   D[i, j] = degC raised at node i's inlet per Watt dissipated by node j.
   Nodes in the same rack interact strongly, neighbouring racks weakly; nodes
   higher in the rack and racks with poor airflow run hotter  -> hotspots.

2. The CRAC supply temperature is set so the *hottest* inlet stays at the
   ASHRAE limit:   T_supply = clip(T_inlet_max - max(inlet_rise), t_sup_min, t_sup_max)
   -> one hotspot forces cold supply air for the WHOLE room (costly).

3. Cooling power uses the widely-cited water-chilled CRAC coefficient-of-
   performance curve (Moore et al., "Making Scheduling Cool", USENIX 2005):
       COP(T) = 0.0068 T^2 + 0.0008 T + 0.458
       P_cool = P_IT / COP(T_supply)
   (verify the coefficients against the paper before citing).

Thermal-aware scheduling therefore lowers energy by (a) keeping the worst inlet
temperature low so the supply can be warmer, and (b) powering off hotspot nodes.
"""
import numpy as np


def cop(t_supply):
    return 0.0068 * t_supply ** 2 + 0.0008 * t_supply + 0.458


class ThermalModel:
    def __init__(self, cfg, n_nodes):
        self.cfg = cfg
        n = n_nodes
        S = max(cfg.nodes_per_rack, 1)
        rack = np.arange(n) // S
        slot = np.arange(n) % S
        n_racks = int(rack.max()) + 1
        pen = np.resize(np.array(cfg.rack_airflow_penalty, float), n_racks)
        g = 0.7 + 0.6 * (slot / (S - 1) if S > 1 else 0.0)          # top-of-rack hotter
        dr = np.abs(rack[:, None] - rack[None, :])
        a = np.where(dr == 0, 0.0030, np.where(dr == 1, 0.0008, 0.0002))
        a[np.arange(n), np.arange(n)] = 0.0060                          # self-recirculation
        self.D = a * g[:, None] * pen[rack][:, None] * cfg.recirc_scale
        self.rack, self.slot = rack, slot

    # ---- cluster-level cooling -------------------------------------------
    def cooling(self, P):
        """returns (P_cool_W, T_supply_C, inlet_rise_vector, thermal_violation_bool)"""
        tot = float(P.sum())
        if tot <= 0:
            return 0.0, self.cfg.t_sup_max, np.zeros_like(P), False
        rise = self.D @ P
        need = self.cfg.t_inlet_max - float(rise.max())
        ts = float(np.clip(need, self.cfg.t_sup_min, self.cfg.t_sup_max))
        return tot / cop(ts), ts, rise, need < self.cfg.t_sup_min

    def cooling_power(self, P):
        return self.cooling(P)[0]

    # ---- placement-time thermal cost ---------------------------------------
    def heat_cost(self, rise, idx, dP):
        """
        Thermal cost (dimensionless) of adding `dP` watts at each candidate node idx.
        = increase of the cluster's worst inlet rise  +  0.25 * the candidate's own
          inlet rise after placement; both normalised by thermal_ref_dt.
        """
        D = self.D
        new = rise[:, None] + D[:, idx] * dP[None, :]
        worst = new.max(axis=0) - rise.max()
        own = new[idx, np.arange(len(idx))]
        return (worst + 0.25 * own) / self.cfg.thermal_ref_dt
