"""
predict.py  (Phase A - predictive)
----------------------------------
Online demand forecasters.  Each predictor is fed the cluster-level demand
series (total CPU or memory of running jobs, one value per step) and returns an
H-step-ahead forecast PLUS an uncertainty estimate (std grows with sqrt(h)).
The controller uses the *upper bound* (mean + z*std) for safety decisions, which
addresses the paper's "workload uncertainty" limitation.

  last  - flat last value (== reactive / no prediction)
  ewma  - exponentially weighted level (flat forecast)
  holt  - damped-trend exponential smoothing
  ar    - ARIMA(p,1,0)-style: AR(p) on first differences, OLS refit each step
  mlp   - small neural regressor (sklearn) on lagged differences  [optional]

(An LSTM can be dropped in by subclassing Predictor and implementing _multi().)
"""
import numpy as np


class Predictor:
    name = "base"

    def __init__(self, H=6, window=72):
        self.H, self.window = H, window
        self.hist, self.err = [], []
        self._cache = None

    def _multi(self, H):
        raise NotImplementedError

    def update(self, y):
        y = float(y)
        if self._cache is not None:
            self.err.append(y - self._cache[0])
        self.hist.append(y)
        self._cache = np.maximum(self._multi(self.H), 0.0)

    def _sigma(self):
        if len(self.err) >= 6:
            return float(np.std(self.err[-48:]))
        return 0.1 * abs(self.hist[-1]) if self.hist else 0.0

    def forecast(self, H=None):
        H = H or self.H
        if self._cache is None:
            return np.zeros(H), np.zeros(H)
        mean = self._cache[:H]
        std = self._sigma() * np.sqrt(np.arange(1, H + 1))
        return mean, std


class LastValue(Predictor):
    name = "last"

    def _multi(self, H):
        return np.full(H, self.hist[-1])


class EWMA(Predictor):
    name = "ewma"

    def __init__(self, H=6, window=72, alpha=0.3):
        super().__init__(H, window)
        self.alpha, self.level = alpha, None

    def _multi(self, H):
        y = self.hist[-1]
        self.level = y if self.level is None else self.alpha * y + (1 - self.alpha) * self.level
        return np.full(H, self.level)


class Holt(Predictor):
    name = "holt"

    def __init__(self, H=6, window=72, alpha=0.5, beta=0.2, phi=0.9):
        super().__init__(H, window)
        self.a, self.b, self.phi = alpha, beta, phi
        self.l = self.t = None

    def _multi(self, H):
        y = self.hist[-1]
        if self.l is None:
            self.l, self.t = y, 0.0
        else:
            prev = self.l
            self.l = self.a * y + (1 - self.a) * (self.l + self.phi * self.t)
            self.t = self.b * (self.l - prev) + (1 - self.b) * self.phi * self.t
        steps = np.cumsum(self.phi ** np.arange(1, H + 1))
        return self.l + steps * self.t


class AR(Predictor):
    name = "ar"

    def __init__(self, H=6, window=72, p=4, damp=0.9, ridge=1e-3):
        super().__init__(H, window)
        self.p, self.damp, self.ridge = p, damp, ridge

    def _multi(self, H):
        y = np.asarray(self.hist[-self.window:])
        p = self.p
        if len(y) < p + 12:
            return np.full(H, y[-1])
        d = np.diff(y)
        n = len(d) - p
        X = np.column_stack([d[i:i + n] for i in range(p)] + [np.ones(n)])
        t = d[p:]
        A = X.T @ X + self.ridge * np.eye(p + 1)
        coef = np.linalg.solve(A, X.T @ t)
        lags = list(d[-p:])
        lvl, out = y[-1], []
        for h in range(H):
            nd = float(np.r_[lags[-p:], 1.0] @ coef) * self.damp
            lvl += nd
            out.append(lvl)
            lags.append(nd)
        cap = 1.6 * max(y.max(), 1e-9)
        return np.clip(out, 0, cap)


class MLP(Predictor):
    name = "mlp"

    def __init__(self, H=6, window=96, p=6, retrain_every=12):
        super().__init__(H, window)
        self.p, self.every, self.model = p, retrain_every, None
        self.scale = 1.0

    def _fit(self):
        from sklearn.neural_network import MLPRegressor
        y = np.asarray(self.hist[-self.window:]) / self.scale
        p, H = self.p, self.H
        X, T = [], []
        for i in range(p, len(y) - H):
            X.append(np.r_[y[i - p:i] - y[i - 1], y[i - 1]])
            T.append(y[i:i + H] - y[i - 1])
        if len(X) < 20:
            return
        self.model = MLPRegressor(hidden_layer_sizes=(16,), max_iter=400, random_state=0, alpha=1e-3)
        self.model.fit(np.array(X), np.array(T))

    def _multi(self, H):
        n = len(self.hist)
        if n == 1:
            self.scale = max(self.hist[0], 1e-9)
        y = np.asarray(self.hist[-self.window:]) / self.scale
        if n >= 40 and (self.model is None or n % self.every == 0):
            try:
                self._fit()
            except Exception:
                self.model = None
        if self.model is None or len(y) < self.p:
            return np.full(H, self.hist[-1])
        x = np.r_[y[-self.p:] - y[-1], y[-1]]
        out = (self.model.predict(x[None, :])[0] + y[-1]) * self.scale
        return out[:H] if len(out) >= H else np.r_[out, np.full(H - len(out), out[-1])]


def make_predictor(name, H=6):
    return {"last": LastValue, "ewma": EWMA, "holt": Holt, "ar": AR, "mlp": MLP}[name](H=H)


def evaluate(series, name, H=6, start=48):
    """Rolling evaluation: MAPE at h=1 and h=H, and empirical coverage of the
    90 % upper bound.  Used for the predictor-comparison experiment."""
    pr = make_predictor(name, H)
    e1, eH, cover, n = [], [], [], 0
    for t in range(len(series) - H):
        pr.update(series[t])
        if t < start:
            continue
        mean, std = pr.forecast(H)
        act = series[t + 1:t + 1 + H]
        e1.append(abs(mean[0] - act[0]) / max(act[0], 1e-9))
        eH.append(abs(mean[-1] - act[-1]) / max(act[-1], 1e-9))
        cover.append(float(np.all(act <= mean + 1.28 * std)))
        n += 1
    return {"mape_1": float(np.mean(e1) * 100), "mape_H": float(np.mean(eH) * 100),
            "coverage_90": float(np.mean(cover) * 100), "n": n}
