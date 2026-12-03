"""P7 기준 판정: E4'(A)와 E5 변형(B)의 dev 검색 결과를 짝지어 비교(P-019 반영).

    PYTHONPATH=src .venv/bin/python scripts/p7_compare.py results/<E4'>_dev results/<E5>_dev

판정(plan/state.json P7 success):
- 주 지표: 다른 기관 청크 비율 차이(B−A)의 묶음 95% 상한 < 0
- 두 단계 참조 해결률·한 번에 답 Recall@5: 차이의 3단 판정 ① 상한 < 0 불합격 ② 하한 ≥ −0.05 합격 ③ 나머지는 점추정 ≥ −0.02면 통과
- 개정 추적: 현재 근거 상위 5 비율 B ≥ A(점추정), 옛 판 청크는 색인에 없어 구조상 0
- 기관 인식 정확도 ≥ 0.90(B에 기관 인식이 있을 때, 지목 문항 ≥ 30)
지연 p95는 이 스크립트가 재지 않는다(scripts/latency.py).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

SEED, N = 0, 2000


def load(d: str) -> dict[str, dict]:
    return {r["q_id"]: r for r in map(json.loads, (Path(d) / "retrieval.jsonl").read_text(encoding="utf-8").splitlines())}


def paired_group_ci(a: list[float], b: list[float], g: list[str]) -> tuple[float, float, float]:
    keys = sorted(set(g))
    idx = {k: i for i, k in enumerate(keys)}
    s = np.zeros(len(keys))
    c = np.zeros(len(keys))
    for x, y, gg in zip(a, b, g):
        s[idx[gg]] += y - x
        c[idx[gg]] += 1
    rng = np.random.default_rng(SEED)
    pick = rng.integers(0, len(keys), size=(N, len(keys)))
    boots = s[pick].sum(1) / c[pick].sum(1)
    lo, hi = np.percentile(boots, [2.5, 97.5])
    return float(s.sum() / c.sum()), float(lo), float(hi)


def three_tier(mean: float, lo: float, hi: float) -> str:
    if hi < 0:
        return "불합격(확실한 하락)"
    if lo >= -0.05:
        return "합격"
    return "통과(판단 불가, 점추정 ≥ −0.02)" if mean >= -0.02 else "불합격(판단 불가, 점추정 < −0.02)"


def main(a_dir: str, b_dir: str) -> int:
    A, B = load(a_dir), load(b_dir)
    if set(A) != set(B):
        raise SystemExit("두 실행의 문항이 다름")
    q = sorted(A)
    out, ok = {}, True

    def rows(kinds):
        return [k for k in q if A[k]["qtype"] in kinds]

    k = [x for x in q if "other_org_top5" in A[x] and "other_org_top5" in B[x]]
    m, lo, hi = paired_group_ci([A[x]["other_org_top5"] for x in k], [B[x]["other_org_top5"] for x in k], [A[x]["group"] for x in k])
    out["주 지표 다른 기관 청크 비율"] = {"n": len(k), "A": round(np.mean([A[x]["other_org_top5"] for x in k]), 4),
                                "B": round(np.mean([B[x]["other_org_top5"] for x in k]), 4), "diff": round(m, 4),
                                "ci95_group": [round(lo, 4), round(hi, 4)], "pass": bool(hi < 0)}
    ok &= bool(hi < 0)
    for name, kinds in (("두 단계 참조 해결률", ("twohop",)), ("한 번에 답 Recall@5", ("fact", "table"))):
        k = rows(kinds)
        m, lo, hi = paired_group_ci([A[x]["hit@5"] for x in k], [B[x]["hit@5"] for x in k], [A[x]["group"] for x in k])
        v = three_tier(m, lo, hi)
        out[name] = {"n": len(k), "A": round(np.mean([A[x]["hit@5"] for x in k]), 4), "B": round(np.mean([B[x]["hit@5"] for x in k]), 4),
                     "diff": round(m, 4), "ci95_group": [round(lo, 4), round(hi, 4)], "판정": v, "pass": bool(v.startswith(("합격", "통과")))}
        ok &= out[name]["pass"]
    k = rows(("revision",))
    a, b = np.mean([A[x]["hit@5"] for x in k]), np.mean([B[x]["hit@5"] for x in k])
    out["개정 추적 현재 근거"] = {"n": len(k), "A": round(a, 4), "B": round(b, 4), "옛 판 청크": "색인에 옛 판 없음(구조상 0)", "pass": bool(b >= a)}
    ok &= bool(b >= a)
    k = [x for x in q if "org_ok" in B[x]]
    if k:
        acc = np.mean([B[x]["org_ok"] for x in k])
        out["기관 인식 정확도"] = {"n": len(k), "B": round(acc, 4), "pass": bool(acc >= 0.90 and len(k) >= 30)}
        ok &= out["기관 인식 정확도"]["pass"]
    else:
        out["기관 인식 정확도"] = {"n": 0, "pass": None, "note": "B에 기관 인식 없음"}
    out["지연 p95"] = {"pass": None, "note": "scripts/latency.py로 따로 잼"}
    out["검색 지표 기준 모두 통과(지연 제외)"] = bool(ok)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
