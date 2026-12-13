"""Conformal p-values: the W1-ACAS gradient, false-alarm rates near alpha on stationary data, recovery after a level
shift, the weight constraints, and the score's floors."""

import math

import numpy as np
import pytest

from kavach.watch.conformal import (
    W1ACAS,
    DriftDetector,
    SlidingConformal,
    conformal_p_value,
    score,
    w1_loss_and_grad,
)
from kavach.watch.forecast import Z90, EwmaForecaster, Forecast


def test_w1_gradient_matches_finite_differences():
    rng = np.random.default_rng(0)
    below = (rng.random((2, 10, 30)) < 0.6).astype(float)
    w = rng.uniform(0.2, 1.0, size=(2, 30))
    _, grad = w1_loss_and_grad(below, w)
    h = 1e-6
    numeric = np.zeros_like(w)
    for k in range(2):
        for c in range(30):
            up, down = w.copy(), w.copy()
            up[k, c] += h
            down[k, c] -= h
            numeric[k, c] = (w1_loss_and_grad(below, up)[0][k] - w1_loss_and_grad(below, down)[0][k]) / (2 * h)
    assert np.allclose(grad, numeric, atol=1e-7)


def test_w1_loss_is_zero_only_for_uniform_ranks():
    batch = 4
    # Ranks exactly at each bin's middle cost little; all ranks at 1 cost the most.
    perfect = np.array([[[1, 0, 0, 0], [1, 1, 0, 0], [1, 1, 1, 0], [1, 1, 1, 1]]], dtype=float)
    worst = np.ones((1, batch, batch))
    w = np.ones((1, batch))
    assert w1_loss_and_grad(perfect, w)[0][0] < w1_loss_and_grad(worst, w)[0][0]
    assert w1_loss_and_grad(worst, w)[0][0] == pytest.approx(0.5)  # integral of |1 - u| over [0, 1]


def alarm_rate(detector_update, values):
    p_values = [detector_update(v) for v in values]
    alarms = [p < alpha for p, alpha in p_values if p is not None]
    return np.mean(alarms), len(alarms)


@pytest.mark.parametrize(("alpha", "steps"), [(0.05, 3000), (0.01, 6000)])
def test_w1acas_false_alarm_rate_is_near_alpha(alpha, steps):
    rng = np.random.default_rng(11)
    detector = W1ACAS(alpha, window=1000)
    rate, n = alarm_rate(
        lambda v: (None if (p := detector.update(v)) is None else p[0], alpha), np.abs(rng.normal(size=steps))
    )
    assert n == steps - math.ceil(1 / alpha)
    assert 0.5 * alpha <= rate <= 1.6 * alpha


def test_aci_false_alarm_rate_is_near_alpha():
    rng = np.random.default_rng(12)
    detector = DriftDetector(0.05, "aci", window=1000)
    readings = [detector.update(v) for v in np.abs(rng.normal(size=3000))]
    alarms = [r.alarm for r in readings if r.p_value is not None]
    assert 0.035 <= np.mean(alarms) <= 0.065
    assert detector.alpha_t == pytest.approx(0.05, abs=0.03)


def test_calibration_scores_give_no_p_value():
    detector = W1ACAS(0.05, window=200)
    assert [detector.update(1.0) for _ in range(20)] == [None] * 20
    assert detector.update(1.0) is not None
    assert DriftDetector(0.1).update(3.0).p_value is None


def test_an_outlier_has_p_zero_and_alarms():
    rng = np.random.default_rng(5)
    detector = DriftDetector(0.01, window=500)
    for v in np.abs(rng.normal(size=300)):
        detector.update(v)
    reading = detector.update(50.0)
    assert reading.p_value == 0.0 and reading.alarm and reading.threshold == 0.01


def test_weights_stay_in_the_box_with_enough_mass():
    rng = np.random.default_rng(6)
    detector = W1ACAS(0.02, window=400)
    for v in np.concatenate([np.abs(rng.normal(size=500)), 3 + np.abs(rng.normal(size=500))]):
        detector.update(v)
    w = detector.weights
    assert w.min() >= 0 and w.max() <= 1
    assert w.sum() >= detector.min_weight - 1e-9


def test_lockstep_streams_match_independent_ones():
    rng = np.random.default_rng(7)
    data = np.abs(rng.normal(size=(3, 400)))
    together = W1ACAS(0.05, streams=3, window=300)
    alone = [W1ACAS(0.05, window=300) for _ in range(3)]
    for t in range(400):
        joint = together.update(data[:, t])
        single = [d.update(data[i, t]) for i, d in enumerate(alone)]
        if joint is None:
            assert all(s is None for s in single)
        else:
            assert np.allclose(joint, [s[0] for s in single])
    assert np.allclose(together.weights, np.vstack([d.weights for d in alone]))


def test_sliding_conformal_matches_the_formula():
    detector = SlidingConformal(0.5, window=3)
    assert detector.update(1.0) is None and detector.update(2.0) is None
    assert detector.update(1.5)[0] == pytest.approx(conformal_p_value(np.array([1.0, 2.0]), 1.5))  # 1 / 3
    detector.update(9.0)
    assert detector.update(0.0)[0] == pytest.approx(3 / 4)  # the window keeps the last three: 2, 1.5, 9


@pytest.mark.parametrize("method", ["w1acas", "aci"])
def test_alarms_after_a_level_shift_then_recovery(method):
    rng = np.random.default_rng(21)
    alpha, shift = 0.01, 1500
    x = np.concatenate([rng.normal(size=shift), 6 + rng.normal(size=2500)])
    forecaster = EwmaForecaster(halflife=30)
    detector = DriftDetector(alpha, method, window=1000)
    alarms = []
    for t in range(1, len(x)):
        forecast = forecaster.forecast(x[None, None, :t], horizon=1)
        value, _ = score(np.array([[x[t]]]), forecast, np.array([0.1]))
        alarms.append(detector.update(float(value[0])).alarm)
    alarms = np.array(alarms)
    # W1-ACAS keeps alarming while the shift is fresh; ACI catches it too, but after two alarms its alpha_t has
    # fallen to about zero (gamma 0.005), so it goes quiet: by design, and why the watch defaults to W1-ACAS.
    assert alarms[shift - 1 : shift + 9].sum() >= (3 if method == "w1acas" else 1)
    assert alarms[shift + 700 :].mean() <= 3 * alpha  # then the watch settles at the new level


def test_score_uses_the_band_and_the_floors():
    p50 = np.array([[[10.0], [0.0]]])
    forecast = Forecast(p50 - Z90, p50, p50 + Z90, model="t", elapsed_ms=0)  # sigma 1 for both features
    value, terms = score(np.array([[13.0, 0.5]]), forecast, np.array([0.5, 0.01]))
    assert terms[0].tolist() == pytest.approx([3.0, 0.5], rel=1e-3) and value[0] == pytest.approx(3.0, rel=1e-3)
    flat = Forecast(p50, p50, p50, model="t", elapsed_ms=0)  # no spread: the floors decide
    value, terms = score(np.array([[11.0, np.nan]]), flat, np.array([0.5, 0.01]))
    assert terms[0].tolist() == [2.0, 0.0]  # a missing observation is not drift


@pytest.mark.parametrize("method", ["w1acas", "aci"])
def test_tied_scores_do_not_alarm(method):
    # Floors make many scores exactly equal (each delta step over the floor): a tie with the running maximum is not
    # evidence of drift, so the alarm rate stays under alpha instead of matching the share of tied ticks.
    rng = np.random.default_rng(31)
    scores = np.where(rng.random(3000) < 0.15, 20.0, rng.random(3000) * 0.1)
    detector = DriftDetector(0.01, method, window=1000)
    readings = [detector.update(float(v)) for v in scores]
    alarms = [r.alarm for r in readings if r.p_value is not None]
    assert np.mean(alarms) <= 0.015
    assert conformal_p_value(np.array([1.0, 2.0, 2.0]), 2.0) == pytest.approx(2 / 4)  # ties count as extreme
