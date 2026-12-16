"""Conformal p-values for the drift watch, with the owner's false-alarm budget alpha.

A key's score per tick is how far its telemetry fell from the forecast, in units of the forecast's own spread, taken
over the features: max_f |y_f - p50_f| / scale_f, with scale_f from the p10..p90 band and never below the feature's
floor (``score``). One score stream per key keeps the p-values calibrated to alpha by construction; the feature with
the largest term is what the alert names.

Two detectors turn a score stream into p-values and alarms:

``W1ACAS`` (Martinez Gil et al., ICLR 2026; a numpy port of IBM granite-tsfm ``tsfm_public/toolkit/w1acas.py``):
the p-value is a weighted rank of the new score among past scores, ``sum_j w_j [past_j >= s] / (1 + sum_j w_j)``, with
one weight per recency position. After each score the weights take AdamW steps on the exact 1-Wasserstein distance
between the last ``batch`` scores' weighted ranks and Uniform(0, 1), then are projected back onto
{0 <= w <= 1, sum(w) >= ceil(1/alpha - 1)}. Alarm when p < alpha. Our assumptions and the reference's quirks that we
keep (two optimiser steps per update, AdamW weight decay 0.01, the proximity prior) are the ones the calibration run
(kavach.tools.calibration) checks.

``ACI`` (Gibbs and Candes 2021): an unweighted conformal p-value over a sliding window, alarm when p < alpha_t, then
alpha_t += gamma (alpha - alarm), so the long-run alarm rate converges to alpha without exchangeability.

Both stay quiet (``p_value`` None) for the first ceil(1/alpha) scores, which only calibrate.

Ties: a past score equal to the new one counts as at least as extreme (the usual conformal convention), and the
weight update's ranks count only strictly smaller scores to match. The reference counts ties the other way, which
is harmless for continuous forecast errors but not for ours: the feature floors make many scores exactly equal (each
0.1 BTC delta step over the floor), and a score tying the running maximum would get p = 0 and alarm. On continuous
scores both conventions give the same p-values.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from kavach.watch.forecast import Z90, Forecast

Method = Literal["w1acas", "aci"]
BAND_TO_SIGMA = 1.0 / (2.0 * Z90)  # (p90 - p10) of a normal is 2 * 1.2816 sigma


def score(
    observed: np.ndarray, forecast: Forecast, floors: np.ndarray, *, step: int = 0
) -> tuple[np.ndarray, np.ndarray]:
    """Per-series scores (max over features) and the per-feature terms, for forecast step ``step``.

    ``observed`` is (series, features); the forecast's quantiles are (series, features, horizon)."""
    p10, p50, p90 = forecast.p10[..., step], forecast.p50[..., step], forecast.p90[..., step]
    scale = np.maximum((p90 - p10) * BAND_TO_SIGMA, floors)
    terms = np.abs(np.asarray(observed, dtype=float) - p50) / scale
    terms = np.where(np.isfinite(terms), terms, 0.0)  # a missing observation is no evidence of drift
    return terms.max(axis=-1), terms


def conformal_p_value(past: np.ndarray, value: float) -> float:
    """sum [past >= value] / (1 + n): the same rank as W1-ACAS with unit weights. Alarm when p < alpha."""
    return float((past >= value).sum()) / (1.0 + past.size)


def w1_loss_and_grad(below: np.ndarray, w: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The exact 1-Wasserstein distance between weighted ranks and Uniform(0, 1), and its gradient in the weights.

    ``below[k, b, c]`` is 1 when past score c of test point b is < that test point; ``w`` is (streams, past). The
    ranks are beta_b = sum_c w_c below_bc / sum_c w_c. Sorted, beta_(i) is compared with the uniform on
    [(i-1)/B, i/B]: the loss is sum_i integral |beta_(i) - u| du. The sort order is held fixed for the gradient, as
    autograd does."""
    batch = below.shape[1]
    lo = np.arange(batch) / batch
    hi = lo + 1.0 / batch
    total = np.maximum(w.sum(axis=1), 1e-12)
    beta = np.einsum("kbc,kc->kb", below, w) / total[:, None]
    order = np.argsort(beta, axis=1)
    ranked = np.take_along_axis(beta, order, axis=1)
    inside = 0.5 * (lo**2 + hi**2) + ranked**2 - ranked * (lo + hi)
    loss = np.where(
        ranked < lo,
        0.5 * (hi**2 - lo**2) - ranked * (hi - lo),
        np.where(ranked > hi, ranked * (hi - lo) - 0.5 * (hi**2 - lo**2), inside),
    ).sum(axis=1)
    slope = np.where(ranked < lo, -(hi - lo), np.where(ranked > hi, hi - lo, 2 * ranked - (lo + hi)))
    grad_beta = np.empty_like(slope)
    np.put_along_axis(grad_beta, order, slope, axis=1)
    grad = (np.einsum("kbc,kb->kc", below, grad_beta) - (grad_beta * beta).sum(axis=1, keepdims=True)) / total[:, None]
    return loss, grad


@dataclass(frozen=True)
class Reading:
    p_value: float | None  # None while calibrating
    threshold: float  # alarm when p_value < threshold (alpha for W1-ACAS, alpha_t for ACI)
    alarm: bool


class W1ACAS:
    """W1-ACAS on ``streams`` independent score streams advanced in lockstep (one per key, or a whole fleet)."""

    def __init__(
        self,
        alpha: float = 0.01,
        *,
        streams: int = 1,
        batch: int = 10,
        lr: float = 1e-3,
        epochs: int = 2,
        window: int = 5000,
        prior: Literal["proximity", "zero"] = "proximity",
        weight_decay: float = 0.01,
        betas: tuple[float, float] = (0.9, 0.999),
        eps: float = 1e-8,
    ) -> None:
        if not 0 < alpha < 1:
            raise ValueError("alpha must be between 0 and 1")
        self.alpha = alpha
        self.calibration = math.ceil(1 / alpha)  # scores that only calibrate
        self.min_weight = math.ceil(1 / alpha - 1)  # the weights may never sum to less than this
        if window < self.calibration + batch:
            raise ValueError(f"window must hold at least {self.calibration + batch} scores")
        self.batch, self.lr, self.epochs, self.window = batch, lr, epochs, window
        self.prior, self.weight_decay, self.betas, self.eps = prior, weight_decay, betas, eps
        self.streams = streams
        self._scores = np.zeros((streams, window))
        self._n = 0
        self._w = np.zeros((streams, window))
        self._w[:, -self.calibration :] = 1.0
        self._m = np.zeros_like(self._w)
        self._v = np.zeros_like(self._w)
        self._t = 0

    @property
    def weights(self) -> np.ndarray:
        """Weights by recency, oldest position first (the last column weighs the most recent score)."""
        return self._w.copy()

    @property
    def calibrating(self) -> bool:
        return self._n < self.calibration

    def _store(self, s: np.ndarray, bt: int) -> None:
        n_new = self._n + 1
        if n_new > self.window:
            self._scores[:, :-1] = self._scores[:, 1:]
            self._scores[:, -1] = s
        else:
            self._scores[:, self._n] = s
            self._n = n_new
            if self.prior == "proximity" and n_new > self.calibration:
                # The window grew: its oldest positions take the weight of their younger neighbour, not zero.
                self._w[:, -n_new : -n_new + bt] = self._w[:, [-n_new + bt]]

    def _adamw(self, grad: np.ndarray) -> None:
        beta1, beta2 = self.betas
        self._t += 1
        self._w *= 1.0 - self.lr * self.weight_decay
        self._m = beta1 * self._m + (1.0 - beta1) * grad
        self._v = beta2 * self._v + (1.0 - beta2) * grad * grad
        bias1, bias2 = 1.0 - beta1**self._t, 1.0 - beta2**self._t
        self._w -= (self.lr / bias1) * self._m / (np.sqrt(self._v) / math.sqrt(bias2) + self.eps)

    def _project(self) -> None:
        """Euclidean projection onto {0 <= w <= 1, sum(w) >= min_weight}: clip(w + mu, 0, 1) with the smallest mu >= 0
        that meets the sum (exact, by bisection; the reference uses an iterative approximation)."""
        clipped = np.clip(self._w, 0.0, 1.0)
        short = clipped.sum(axis=1) < self.min_weight
        if short.any():
            w = self._w[short]
            lo = np.zeros(len(w))
            hi = 1.0 - w.min(axis=1)  # w + hi >= 1 everywhere: the sum is the window length
            for _ in range(50):
                mid = (lo + hi) / 2
                enough = np.clip(w + mid[:, None], 0.0, 1.0).sum(axis=1) >= self.min_weight
                hi, lo = np.where(enough, mid, hi), np.where(enough, lo, mid)
            clipped[short] = np.clip(w + hi[:, None], 0.0, 1.0)
        self._w = clipped

    def _fit_weights(self, concat: np.ndarray, past_len: int) -> None:
        tests = concat[:, -self.batch :]
        windows = sliding_window_view(concat[:, :-1], past_len, axis=1)  # (streams, batch, past_len)
        below = (windows < tests[:, :, None]).astype(np.float32)  # strict: a tie is not below (see the p-value)
        for _ in range(self.epochs):
            _, grad_w = w1_loss_and_grad(below, self._w[:, -past_len:])
            grad = np.zeros_like(self._w)
            grad[:, -past_len:] = grad_w
            self._adamw(grad)
            self._project()

    def update(self, scores: np.ndarray | float) -> np.ndarray | None:
        """p-values for one new score per stream (None while calibrating). Each p-value uses only weights learned
        before this score; the score then joins the weight update."""
        s = np.asarray(scores, dtype=float).reshape(self.streams)
        if self.calibrating:
            self._store(s, 1)
            return None
        concat = np.concatenate([self._scores[:, : self._n], s[:, None]], axis=1)
        length = self._n + 1
        feasible = length >= self.min_weight + self.batch
        bt = self.batch if feasible else 1
        past_len = length - bt
        past = concat[:, length - 1 - past_len : length - 1]
        w = self._w[:, -past_len:]
        p = (w * (past >= s[:, None])).sum(axis=1) / (1.0 + w.sum(axis=1))
        if feasible:
            self._fit_weights(concat, past_len)
        self._store(s, bt)
        return p


class SlidingConformal:
    """Unweighted conformal p-values over the last ``window`` scores, for ``streams`` streams in lockstep."""

    def __init__(self, alpha: float = 0.01, *, streams: int = 1, window: int = 5000) -> None:
        self.calibration = math.ceil(1 / alpha)
        self.streams, self.window = streams, window
        self._scores = np.zeros((streams, window))
        self._n = 0

    @property
    def calibrating(self) -> bool:
        return self._n < self.calibration

    def update(self, scores: np.ndarray | float) -> np.ndarray | None:
        s = np.asarray(scores, dtype=float).reshape(self.streams)
        p = None
        if not self.calibrating:
            past = self._scores[:, : self._n]
            p = (past >= s[:, None]).sum(axis=1) / (1.0 + self._n)
        if self._n < self.window:
            self._scores[:, self._n] = s
            self._n += 1
        else:
            self._scores[:, :-1] = self._scores[:, 1:]
            self._scores[:, -1] = s
        return p


class DriftDetector:
    """One key's alarm: W1-ACAS (p < alpha) or ACI (p < alpha_t, alpha_t adapted after every tick)."""

    def __init__(self, alpha: float = 0.01, method: Method = "w1acas", *, gamma: float = 0.005, window: int = 5000):
        self.alpha, self.method, self.gamma = alpha, method, gamma
        self.alpha_t = alpha
        self._p: W1ACAS | SlidingConformal = (
            W1ACAS(alpha, window=window) if method == "w1acas" else SlidingConformal(alpha, window=window)
        )

    def update(self, value: float) -> Reading:
        p = self._p.update(value)
        threshold = self.alpha if self.method == "w1acas" else self.alpha_t
        if p is None:
            return Reading(None, threshold, False)
        p_value = float(p[0])
        alarm = p_value < threshold
        if self.method == "aci":
            self.alpha_t += self.gamma * (self.alpha - float(alarm))
        return Reading(p_value, threshold, alarm)
