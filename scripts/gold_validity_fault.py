"""정답 유효성 점검의 결함 주입(P6 기준: '근거 문장 삭제에서 만료를 잡아냄').

실제 평가셋 v2와 v2f 문서 줄로 두 가지를 해 본다.
1) 근거 삭제: 답이 있는 문항을 종류별로 고르게 시드로 뽑아, 그 답 줄을 문서 줄 사본에서 지운다
   → 뽑힌 문항이 모두 '만료'여야 한다(놓침 0). 같은 줄을 근거로 쓰는 다른 문항이 함께 만료되는 것은 정상이고 따로 보고.
2) 엉뚱한 줄 삭제: 어떤 문항의 근거도 아닌 줄을 같은 수만큼 지운다 → 만료 0이어야 한다(헛경보 0).

    PYTHONPATH=src .venv/bin/python scripts/gold_validity_fault.py
결과는 data/v2/work/evalset/gold_validity_fault.json(gitignore, 원문 없음: 문항 ID·사유만).
"""
from __future__ import annotations

import json
import random
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragkit.evalset import load_evalset  # noqa: E402
from ragkit.gold_validity import DocText, _n, check, index_lines, summary  # noqa: E402

EVALSET = ROOT / "data/v2/work/evalset/evalset_v2.jsonl"
INDEX = ROOT / "data/index/9c6962076c81"
SEED, PER_TYPE = 20261203, 6


def evidence_lines(doc_lines: list[str], ev: str) -> set[int]:
    """답 줄이 차지하는 줄 번호: 한 줄과 같으면 그 줄, 여러 줄에 걸치면(표 행 등) 이어 붙인 구간의 줄들."""
    e = _n(ev)
    hit = {j for j, x in enumerate(doc_lines) if _n(x) == e}
    if hit:
        return hit
    ns = [_n(x) for x in doc_lines]
    for a in range(len(ns)):
        acc = ""
        for b in range(a, len(ns)):
            acc += ns[b]
            if e in acc:
                return set(range(a, b + 1))
            if len(acc) > len(e) + 2000:
                break
    return set()


def main() -> int:
    items = load_evalset(EVALSET)
    base = index_lines(INDEX)
    assert summary(check(items, DocText(base)))["expired"] == [], "주입 전에 이미 만료가 있음"
    ans = [i for i in items if i.answerable]
    by = defaultdict(list)
    for i in sorted(ans, key=lambda i: i.q_id):
        by[i.qtype].append(i)
    rng = random.Random(SEED)
    picked = [x for t in sorted(by) for x in rng.sample(by[t], min(PER_TYPE, len(by[t])))]

    # 1) 근거 삭제
    drop = defaultdict(set)
    for i in picked:
        rows = evidence_lines(base[i.doc_id], i.evidence)
        assert rows, f"{i.q_id}: 답 줄 위치를 못 찾음"
        drop[i.doc_id] |= rows
    docs = {d: [x for j, x in enumerate(ls) if j not in drop.get(d, set())] for d, ls in base.items()}
    res = check(items, DocText(docs))
    expired = set(summary(res)["expired"])
    missed = sorted({i.q_id for i in picked} - expired)
    extra = sorted(expired - {i.q_id for i in picked})
    why = {r["q_id"]: r.get("why") for r in res if r["q_id"] in extra}

    # 2) 엉뚱한 줄 삭제(어떤 문항의 답·보조·출발 줄과도 겹치지 않는 줄)
    used = defaultdict(set)
    for i in ans:
        used[i.doc_id] |= evidence_lines(base[i.doc_id], i.evidence)
        for a in i.meta.get("aux_evidence", []):
            used[i.doc_id] |= evidence_lines(base[i.doc_id], a)
        if i.meta.get("src_line") and i.meta.get("src_doc") in base:
            used[i.meta["src_doc"]] |= evidence_lines(base[i.meta["src_doc"]], i.meta["src_line"])
    pool = [(d, j) for d in sorted(used) for j in range(len(base[d])) if j not in used[d] and len(_n(base[d][j])) >= 10]
    noise = rng.sample(pool, sum(len(v) for v in drop.values()))
    nd = defaultdict(set)
    for d, j in noise:
        nd[d].add(j)
    docs2 = {d: [x for j, x in enumerate(ls) if j not in nd.get(d, set())] for d, ls in base.items()}
    # 엉뚱한 줄을 지워도, 남은 글자를 이어 붙인 결과에 근거가 우연히 새로 생기거나 사라지면 안 됨
    false_alarm = summary(check(items, DocText(docs2)))["expired"]

    out = {"seed": SEED, "per_type": PER_TYPE, "picked": len(picked), "picked_by_type": {t: min(PER_TYPE, len(v)) for t, v in sorted(by.items())},
           "deleted_lines": sum(len(v) for v in drop.values()), "caught": len(picked) - len(missed), "missed": missed,
           "also_expired_same_line": extra, "also_expired_why": why, "noise_deleted": len(noise), "false_alarm": false_alarm}
    (ROOT / "data/v2/work/evalset/gold_validity_fault.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if not missed and not false_alarm else 1


if __name__ == "__main__":
    sys.exit(main())
