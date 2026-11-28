"""
scoring.py - placement scores (vectorised over candidate nodes). Lower = better.

fas : paper Alg.1  Score = RFI_after + w*(f_c+f_m),  w=2.0 short / 0.5 long
bf  : best fit (tightest residual)            [online form of the paper's BFD]
drf : dominant-share after placement
ff  : first feasible node (handled in the simulator)

One deliberate fix vs. the literal paper formula: when a placement leaves *no*
residual at all (f_c = f_m = 0) the node is perfectly packed -> RFI_after = 0,
not 1 (the paper's epsilon makes it 1, which would penalise perfect packing).
"""
import numpy as np

EPS = 1e-12


def score_fas(free_c, free_m, cap_c, cap_m, c, m, is_short):
    fc = np.maximum((free_c - c) / cap_c, 0.0)
    fm = np.maximum((free_m - m) / cap_m, 0.0)
    tot = fc + fm
    rfi = np.where(tot < 1e-9, 0.0, 1.0 - np.minimum(fc, fm) / (np.maximum(fc, fm) + EPS))
    w = 2.0 if is_short else 0.5
    return rfi + w * tot


def score_bf(free_c, free_m, cap_c, cap_m, c, m, is_short):
    return (free_c - c) / cap_c + (free_m - m) / cap_m


def score_drf(free_c, free_m, cap_c, cap_m, c, m, is_short):
    return np.maximum((cap_c - free_c + c) / cap_c, (cap_m - free_m + m) / cap_m)


def score_fas_norfi(free_c, free_m, cap_c, cap_m, c, m, is_short):
    """DIAGNOSTIC: FAS score without the RFI term (leftover term only)."""
    fc = np.maximum((free_c - c) / cap_c, 0.0)
    fm = np.maximum((free_m - m) / cap_m, 0.0)
    return (2.0 if is_short else 0.5) * (fc + fm)


def score_fas_rfionly(free_c, free_m, cap_c, cap_m, c, m, is_short):
    """DIAGNOSTIC: FAS score with only the RFI term (w = 0)."""
    fc = np.maximum((free_c - c) / cap_c, 0.0)
    fm = np.maximum((free_m - m) / cap_m, 0.0)
    tot = fc + fm
    return np.where(tot < 1e-9, 0.0, 1.0 - np.minimum(fc, fm) / (np.maximum(fc, fm) + EPS))


def score_fas_sla(free_c, free_m, cap_c, cap_m, c, m, is_short,
                  used_c=None, used_m=None):
    """FAS score with an SLA-aware crowding penalty for long jobs.

    For long jobs (is_short=False) add 0.2 * over_util_fraction when the
    target node's CPU or memory utilisation would exceed 0.75 after placement.
    Short jobs are scored identically to stock FAS.
    """
    fc = np.maximum((free_c - c) / cap_c, 0.0)
    fm = np.maximum((free_m - m) / cap_m, 0.0)
    tot = fc + fm
    rfi = np.where(tot < 1e-9, 0.0, 1.0 - np.minimum(fc, fm) / (np.maximum(fc, fm) + EPS))
    w = 2.0 if is_short else 0.5
    base = rfi + w * tot
    if is_short or used_c is None or used_m is None:
        return base
    # Utilisation after placing this job
    util_c = np.minimum((used_c + c) / cap_c, 1.0)
    util_m = np.minimum((used_m + m) / cap_m, 1.0)
    over_c = np.maximum(util_c - 0.75, 0.0) / 0.25   # fraction above 0.75 (0..1)
    over_m = np.maximum(util_m - 0.75, 0.0) / 0.25
    over_frac = np.maximum(over_c, over_m)
    return base + 0.2 * over_frac


SCORERS = {"fas": score_fas, "bf": score_bf, "drf": score_drf,
           "fas_norfi": score_fas_norfi, "fas_rfionly": score_fas_rfionly,
           "fas_sla": score_fas_sla}
