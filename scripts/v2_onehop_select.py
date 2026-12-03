"""한 번에 답 합성 24개 고르기(규칙: plan/evidence/P6_twohop_protocol.md '한 번에 답 합성 24개 고르는 규칙').

입력(gitignore): data/v2/work/onehop/synth/<tag>/candidates.json, review_result.json(사람 검수 결과).
출력(gitignore): data/v2/work/onehop/synth/<tag>/selected.json
"""

from __future__ import annotations

import json
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAG = "724bffac540d"
SEED, N, PER_ORG = 20261202, 24, 2
N_TABLE = round(24 * 38 / 96)          # = 10, v1 재사용 96개의 표 비율에 맞춤
QUOTA = {"table": N_TABLE, "fact": N - N_TABLE}


def usable(tag: str = TAG) -> list[dict]:
    d = ROOT / "data/v2/work/onehop/synth" / tag
    C = [c for c in json.loads((d / "candidates.json").read_text(encoding="utf-8")) if not c["drop"]]
    R = json.loads((d / "review_result.json").read_text(encoding="utf-8"))
    # 사람 지적으로 근거를 바로잡은 문항(검수 화면이 보여 준 값과 같게, v2_onehop_review.OVERRIDE)
    ov = json.loads((ROOT / "data/v2/work/onehop/overrides.json").read_text(encoding="utf-8"))
    out = []
    for n, c in enumerate(C, 1):
        k = f"S{n:02d}"
        if k in ov:
            c = {**c, **{x: ov[k][x] for x in ("evidence", "question", "answer")}}
        v = R["verdict"][k]
        if v == "버림":
            continue
        fix = R["fix"].get(k, {})
        out.append({"key": k, "org": c["org"], "qtype": c["qtype"], "doc_id": c["doc_id"], "evidence": c["evidence"],
                    "question": fix.get("q", c["question"]), "answer": fix.get("answer", c["answer"]),
                    "review": v})
    return out


def select(items: list[dict]) -> list[dict]:
    pool = sorted(items, key=lambda x: x["key"])
    random.Random(SEED).shuffle(pool)
    per, typ, got = Counter(), Counter(), []
    for x in pool:
        if per[x["org"]] < PER_ORG and typ[x["qtype"]] < QUOTA[x["qtype"]]:
            got.append(x)
            per[x["org"]] += 1
            typ[x["qtype"]] += 1
        if len(got) == N:
            break
    return sorted(got, key=lambda x: x["key"])


def main() -> int:
    items = usable()
    got = select(items)
    out = ROOT / "data/v2/work/onehop/synth" / TAG / "selected.json"
    out.write_text(json.dumps(got, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"사용 가능 {len(items)} → 선택 {len(got)} · 유형 {dict(Counter(x['qtype'] for x in got))} · "
          f"기관 {len({x['org'] for x in got})}개 · 고침 {sum(x['review'] == '고침' for x in got)}")
    if len(got) < N:
        print("미달: 사람 결정 필요", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
