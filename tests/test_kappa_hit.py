import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("kh", Path(__file__).parents[1] / "scripts/kappa_hit.py")
kh = importlib.util.module_from_spec(spec); spec.loader.exec_module(kh)


def test_cohen_kappa_known_values():
    assert kh.cohen_kappa([True, False] * 5, [True, False] * 5) == 1.0
    # 20쌍: 일치 16(참참 8, 거짓거짓 8), 불일치 4 → po 0.8, pe 0.5 → κ 0.6
    a = [True] * 10 + [False] * 10
    b = [True] * 8 + [False] * 2 + [False] * 8 + [True] * 2
    assert abs(kh.cohen_kappa(a, b) - 0.6) < 1e-9
    assert abs(kh.cohen_kappa([True, True, False, False], [False, False, True, True]) + 1.0) < 1e-9
