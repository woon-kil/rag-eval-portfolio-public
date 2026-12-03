"""P6 개정 추적 문항 Claude 초안 도구(R-149). 원문이 든 출력은 data/v2/work/revision(커밋 안 함).

    PYTHONPATH=src .venv/bin/python scripts/v2_revision_draft.py locate R004 [낱말]   # 현재 판 색인 문서와 줄 찾기
    PYTHONPATH=src .venv/bin/python scripts/v2_revision_draft.py check            # drafts.json 규칙 검사
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v2_twohop_write import doc_lines, norm, titles  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ITEMS = ROOT / "data/v2/work/P5_revision_items.json"
ANS = ROOT / "plan/evidence/P5_revision_answers.json"
WORK = ROOT / "data/v2/work/revision"
RULE = {"target": 18, "per_reg": 2, "min_regs": 10, "max_overlap": 0.35}


def items() -> dict[str, dict]:
    A = json.loads(ANS.read_text())["answers"]
    return {x["id"]: x for x in json.loads(ITEMS.read_text())["items"] if A[x["id"]]["changed"] == "yes"}


def find_doc(it: dict, T: dict, L: dict) -> list[str]:
    org = re.sub(r"[()（）주\s]", "", it["org"])[:4]
    reg = norm(re.sub(r"[()]", "", it["reg"]))
    return [d for d, (o, t) in T.items() if d in L and org in norm(o + t) and reg in norm(t)]


def overlap(q: str, ev: str) -> float:
    from ragkit.evalset import lexical_overlap
    return lexical_overlap(q, ev)


def check() -> int:
    I, T, L = items(), titles(), doc_lines()
    D = json.loads((WORK / "drafts.json").read_text())
    bad = 0
    for d in D:
        it, lines = I[d["rid"]], L[d["doc"]]
        ev = lines[d["line"]]
        p = []
        if norm(d["akey"]) not in norm(ev): p.append("답 핵심어가 근거 줄에 없음")
        if d.get("old_key") and norm(d["old_key"]) in norm(ev): p.append("옛 값이 근거 줄에 있음")
        if re.sub(r"[()（）주\s]", "", it["org"])[:4] not in norm(d["q"]): p.append("기관 이름 없음")
        ov = overlap(d["q"], ev)
        if ov > RULE["max_overlap"]: p.append(f"겹침 {ov:.2f}")
        bad += bool(p)
        print(d["rid"], f"{ov:.2f}", "OK" if not p else p)
    regs = Counter((I[d["rid"]]["org"], I[d["rid"]]["reg"]) for d in D)
    print(f"문항 {len(D)}/{RULE['target']} 규정 {len(regs)}(≥{RULE['min_regs']}) 규정당 최대 {max(regs.values())}(≤{RULE['per_reg']}) 조문 중복 {len(D) - len({d['rid'] for d in D})} 문제 {bad}")
    return bad


if __name__ == "__main__":
    if sys.argv[1] == "locate":
        I, T, L = items(), titles(), doc_lines()
        it = I[sys.argv[2]]
        for d in find_doc(it, T, L):
            print("DOC", d, T[d])
            art = it["article"]
            for j, x in enumerate(L[d]):
                if x.startswith(art + "(") or (len(sys.argv) > 3 and sys.argv[3] in x):
                    print(f"  {j}: {x[:260]}")
    elif sys.argv[1] == "check":
        sys.exit(1 if check() else 0)
