"""Tests for the Chebyshev intlen sweep."""

import math

import numpy as np
import pytest

from space_map_data.export.position.probes import sizing

DAY_S = 86_400.0
T0 = 8.0e8


def test_same_segment_count_is_fitted_once(monkeypatch: pytest.MonkeyPatch) -> None:
    # On a 1-day sub-chunk, 30, 10, 3 and 1 d all give one segment.
    calls: list[float] = []

    def fake(_n, _c, _t0, _t1, seg_s, *_a):
        calls.append(seg_s)
        return np.zeros((1, 3, 12)), 1e9

    monkeypatch.setattr(sizing, "_fit_chebyshev_subchunk", fake)
    fit = sizing._fit_chebyshev_only(-1, 499, T0, T0 + DAY_S, 10.0, 144, math.inf)
    assert calls == [DAY_S] + [d * DAY_S for d in sizing.INTLEN_SWEEP_DAYS[4:]]
    assert fit.detail == "intlen=30.0d OVER_THRESH"
