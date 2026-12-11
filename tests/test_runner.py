

def test_latency_summary_skips_warmup():
    from ragkit.runner import latency_summary
    s = latency_summary([5000.0] + [100.0] * 19 + [600.0])
    assert s["n"] == 20 and s["warmup_excluded"] == 1 and s["first_ms"] == 5000.0
    assert s["p50_ms"] == 100.0 and s["max_ms"] == 600.0 and 100.0 < s["p95_ms"] <= 600.0
    assert latency_summary([]) == {"n": 0}
