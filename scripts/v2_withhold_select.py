"""P-018 참조 대상 없음 20문항 고르기(문항별 제외 방식).

규칙(결과를 보기 전에 plan/evidence/P6_twohop_protocol.md에 고정):
- 재료: 사람이 확인한 두 단계 문항 62개(Claude 초안 33 + 사람 작성 29, 건너뛰기 동의한 W003-1 제외).
- 제외: 같은 기관 겹침 확인에서 '예'·'애매함'인 문항(check_result.json).
- 뽑기: 남은 문항을 키 순으로 정렬해 시드 20261202로 섞고, 기관당 최대 2개가 되도록 앞에서부터 20개.
- 문항: 질문은 두 단계 문항 그대로(검수에서 고친 질문이면 고친 것), exclude_docs = [대상 규정 문서],
  기대 답 = '제공된 규정에는 답이 없음'(+ 출발 규정이 대상 규정으로 넘긴다는 설명).

입력·출력은 모두 gitignore된 data/v2/work/notarget/withhold/ 아래(원문 줄 없음, 질문은 사람·검수 산출물).
"""

from __future__ import annotations

import json
import random
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import v2_twohop_review as TR  # noqa: E402

WORK = ROOT / "data" / "v2" / "work" / "notarget" / "withhold"
SEED, N, PER_ORG = 20261202, 20, 2
ANSWER = "제공된 규정에는 답이 없습니다. 「{src}」은(는) 이 내용을 「{tgt}」에 따르도록 하는데, 「{tgt}」은(는) 검색 대상에 없습니다."


def pool() -> list[dict]:
    ov = {x["key"]: x for x in json.loads((WORK / "overlap.json").read_text(encoding="utf-8"))}
    hq = json.loads((WORK / "human_qa.json").read_text(encoding="utf-8"))
    fix = json.loads((WORK / "review_fix.json").read_text(encoding="utf-8"))
    chk = json.loads((WORK / "check_result.json").read_text(encoding="utf-8"))
    remap = json.loads((ROOT / "data/v2/work/twohop/remap_v2f.json").read_text(encoding="utf-8"))
    s = (TR.WORK / "index.html").read_text(encoding="utf-8")
    D = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', s, re.S).group(1).replace("<\\/", "</"))
    meta = {x["id"]: x for x in D["items"]}
    claude = {x["key"]: x for x in TR.data()["items"]}
    drop = set(chk["yes"]) | set(chk["unsure"])
    # 두 단계 검수에서 건너뛰기로 사람이 동의한 쌍(SKIPS, info 제외)은 두 단계 문항이 아니므로 재료에서 뺀다.
    # 사람이 쓴 W003-1이 여기 해당(대상 규정에 넘겨받은 내용이 없음, 2026-12-02 '모두 동의').
    skipped = {s["key"] for s in TR.SKIPS if not s.get("info")}
    out = []
    for k in sorted(ov):
        if k in skipped:
            continue
        m = meta[k[:4]]
        tgt = remap[k]["tgt_to"][0] if k in remap and k != "rule" else ov[k]["tgt_doc"]
        if k in claude:
            q, by = fix.get(k, claude[k]["q"]), "claude_draft"
        else:
            q, by = hq[k]["q"], "human"
        out.append({"key": k, "org": m["org"], "q": q, "by": by, "src_doc": m["src"], "src_title": m["src_title"],
                    "tgt_doc": tgt, "tgt_title": m["tgt_title"], "dropped": k in drop})
    return out


def select(items: list[dict]) -> list[dict]:
    cand = sorted((x for x in items if not x["dropped"]), key=lambda x: x["key"])
    random.Random(SEED).shuffle(cand)
    per, got = Counter(), []
    for x in cand:
        if per[x["org"]] < PER_ORG:
            got.append(x)
            per[x["org"]] += 1
        if len(got) == N:
            break
    return sorted(got, key=lambda x: x["key"])


def main() -> None:
    items = pool()
    got = select(items)
    drafts = [{"id": "NW" + x["key"][1:], "from_twohop": x["key"], "org": x["org"], "q": x["q"],
               "source": f"{x['by']}(두 단계) → 대상 제외", "exclude_docs": [x["tgt_doc"]],
               "src_title": x["src_title"], "tgt_title": x["tgt_title"],
               "answer": ANSWER.format(src=x["src_title"], tgt=x["tgt_title"])} for x in got]
    (WORK / "drafts.json").write_text(json.dumps(drafts, ensure_ascii=False, indent=1), encoding="utf-8")
    n_pool = sum(not x["dropped"] for x in items)
    print(f"재료 {len(items)} · 제외 {len(items) - n_pool} · 후보 {n_pool} · 기관 {len({x['org'] for x in items if not x['dropped']})} → 선택 {len(got)}")
    print("출처:", dict(Counter(x["by"] for x in got)), "· 기관:", dict(Counter(x["org"] for x in got)))


if __name__ == "__main__":
    main()
