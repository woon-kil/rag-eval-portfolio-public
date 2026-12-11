"""P10 평가셋 v3 한 번에 답 문항 후보. v2 합성(v2_onehop_synth.py)과 같은 지시문·스키마·모델·발췌 방식이고,
재료만 '평가셋 v2가 쓰지 않는 코퍼스 문서'(v2f 250개 중 107개)로 바꾼다. 맥북에서 실행(API 키는 .env, 출력하지 않음).

    PYTHONPATH=src .venv/bin/python scripts/v3_onehop_synth.py prepare [--n N]                 # 요청 + 최악 비용(호출 없음)
    PYTHONPATH=src .venv/bin/python scripts/v3_onehop_synth.py smoke  TAG --cap C --approval R-xxx
    PYTHONPATH=src .venv/bin/python scripts/v3_onehop_synth.py submit TAG --cap C --approval R-xxx
    PYTHONPATH=src .venv/bin/python scripts/v3_onehop_synth.py fetch  TAG

규칙(호출 전에 고정):
- 재료: 색인 v2f(9c6962076c81) 문서 중 평가셋 v2 문항의 정답 문서·원 규정(meta.src_doc) 어디에도 쓰이지 않은 문서.
  기관별로 돌아가며(시드 20261205) N개, 문서마다 질문 1개(표·본문 반반을 노림). 그래서 v2 dev와 문서를 공유하는 묶음이 없다.
- 자동 검사·사람 검수·지출 기록은 v2와 같다. 결과: data/v3/work/onehop/synth/<TAG>/ (원문 포함, 커밋 안 함)
"""
from __future__ import annotations

import ast
import collections
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
import v2_onehop_synth as V2  # noqa: E402

V2.N_DOCS = 90
V2.SEED = 20261205
V2.OUT = ROOT / "data/v3/work/onehop/synth"
EVALSET_V2 = ROOT / "data/v2/work/evalset/evalset_v2.jsonl"


def v2_used_docs() -> set[str]:
    used = set()
    for line in EVALSET_V2.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        it = json.loads(line)
        if it.get("doc_id"):
            used.add(it["doc_id"])
        m = it.get("meta") or {}
        if isinstance(m, str):
            try:
                m = ast.literal_eval(m)
            except (ValueError, SyntaxError):
                m = {}
        if isinstance(m, dict) and m.get("src_doc"):
            used.add(m["src_doc"])
    return used


def choose(texts: dict[str, str], T: dict) -> list[str]:
    used = v2_used_docs()
    new = sorted(d for d in texts if d not in used)
    by = collections.defaultdict(list)
    rng = random.Random(V2.SEED)
    for d in new:
        by[T[d][0]].append(d)
    for o in by:
        rng.shuffle(by[o])
    orgs = sorted(by)
    rng.shuffle(orgs)
    pick = []
    while len(pick) < V2.N_DOCS and any(by.values()):
        for o in orgs:
            if by[o] and len(pick) < V2.N_DOCS:
                pick.append(by[o].pop())
    return pick


V2.choose = choose

if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "smoke", "submit", "fetch"])
    ap.add_argument("tag", nargs="?")
    ap.add_argument("--n", type=int, default=V2.N_DOCS, help="prepare 때 문서 수")
    ap.add_argument("--cap", type=float)
    ap.add_argument("--approval")
    a = ap.parse_args()
    V2.N_DOCS = a.n
    if a.cmd == "prepare":
        V2.prepare()
    elif a.cmd == "fetch":
        V2.fetch(a.tag)
    else:
        if not (a.cap and a.approval):
            raise SystemExit("--cap과 --approval이 필요")
        (V2.smoke if a.cmd == "smoke" else V2.submit)(a.tag, a.cap, a.approval)
