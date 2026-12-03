import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("ml", Path(__file__).parents[1] / "scripts/measure_latency.py")
ml = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ml)


def test_percentiles_match_numpy_linear():
    import numpy as np
    xs = [5.0, 1.0, 9.0, 3.0, 7.0, 2.0, 10.0]
    for q in (0, 50, 95, 100):
        assert ml.pct(xs, q) == pytest.approx(float(np.percentile(xs, q)))
    s = ml.stats(xs)
    assert s["n"] == 7 and s["max"] == 10.0 and s["p50"] == 5.0
    with pytest.raises(ValueError):
        ml.pct([], 50)
