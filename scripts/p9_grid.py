"""P9 격자 탐색(P-021): 기준선(E5를 같은 코드로 다시 잰 것)과 후보를 dev에서 짝지어 비교한다. 채택하지 않는다.

    PYTHONPATH=src .venv/bin/python scripts/p9_grid.py results/<기준선>_dev results/<후보>_dev ... [--out 파일]

후보마다: MRR@10 차이와 짝지은 묶음 부트스트랩 95% 구간(2000회, seed 0), Recall@5 차이(전체·유형별),
다른 기관 청크 비율, 결과가 바뀐 문항 수. '여지 있음' = MRR@10 차이 하한 > 0(플랜 P9 기준 (1)).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

KINDS = {"onehop": ("fact", "table"), "twohop": ("twohop",), "revision": ("revision",)}


def load(d: Path) -> tuple[dict, dict]:
    rows = {r["q_id"]: r for r in map(json.loads, (d / "retrieval.jsonl").open(encoding="utf-8"))}
    return rows, json.loads((d / "summary.json").read_text(encoding="utf-8"))


def paired_ci(diff: np.ndarray, groups: list[str], n: int = 2000, seed: int = 0) -> tuple[float, float]:
    gs = sorted(set(groups))
    idx = {g: [i for i, x in enumerate(groups) if x == g] for g in gs}
    rng = np.random.default_rng(seed)
    bs = []
    for _ in range(n):
        ii = [i for g in rng.choice(gs, len(gs)) for i in idx[g]]
        bs.append(float(diff[ii].mean()))
    lo, hi = np.percentile(bs, [2.5, 97.5])
    return float(lo), float(hi)


def compare(base: Path, cand: Path) -> dict:
    A, _ = load(base)
    B, sb = load(cand)
    if set(A) != set(B):
        raise SystemExit(f"문항이 다름: {base.name} vs {cand.name}")
    q = sorted(k for k in A if A[k].get("rr@10") is not None)
    groups = [A[k].get("group") or k for k in q]
    d_rr = np.array([B[k]["rr@10"] - A[k]["rr@10"] for k in q])
    d_hit = np.array([B[k]["hit@5"] - A[k]["hit@5"] for k in q])
    lo, hi = paired_ci(d_rr, groups)
    by = {}
    for name, types in KINDS.items():
        sel = [i for i, k in enumerate(q) if A[k]["qtype"] in types]
        if sel:
            by[name] = {"n": len(sel), "recall5_diff": round(float(d_hit[sel].mean()), 4)}
    oo = [B[k].get("other_org_top5") for k in q if B[k].get("other_org_top5") is not None]
    return {"candidate": sb.get("name"), "dir": cand.name, "n": len(q), "groups": len(set(groups)),
            "mrr10_diff": round(float(d_rr.mean()), 4), "mrr10_ci95": [round(lo, 4), round(hi, 4)],
            "headroom": lo > 0, "recall5_diff": round(float(d_hit.mean()), 4), "by_kind": by,
            "other_org_top5": round(float(np.mean(oo)), 4) if oo else None,
            "items_changed": int((d_rr != 0).sum()), "items_up": int((d_rr > 0).sum()), "items_down": int((d_rr < 0).sum())}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("cands", nargs="+")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    base = Path(a.base)
    _, sb = load(base)
    rows = [compare(base, Path(c)) for c in a.cands]
    out = {"base": {"name": sb.get("name"), "dir": base.name, "mrr10": sb["metrics"]["rr@10"]["mean"],
                    "recall5": sb["metrics"]["hit@5"]["mean"]},
           "candidates": rows, "any_headroom": any(r["headroom"] for r in rows)}
    text = json.dumps(out, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
