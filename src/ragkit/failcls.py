"""검색 실패 분류(P9, v3 플랜 'D1·O1·V1과 순위 밀림 유형').

한 문항의 검색 결과(retrieval.jsonl 한 행)를 정답 문서·기관·판 정보와 맞대어 실패 유형 하나를 붙인다.
규칙은 사람 확인 전에 고정한다(2026-12-05). 여러 유형에 해당하면 아래 순서로 첫 번째.

  OK  정답 청크가 1위
  V1  낡은 판: 상위 5에 정답 규정의 옛 판(현행 아님) 문서가 있음
  D1  위임 미해결: 두 단계(twohop) 문항인데 1위가 위임하는 쪽 원 규정(meta.src_doc) — 위임받은 규정까지 못 감
  O1  다른 기관 출처: 1위 청크가 정답과 다른 기관의 규정
  P1  순위 밀림·같은 규정: 정답이 2~10위, 1위는 정답과 같은 규정의 다른 부분
  P2  순위 밀림·다른 규정: 정답이 2~10위, 1위는 같은 기관의 다른 규정
  M1  놓침: 정답 청크가 상위 10에 없음(위 어디에도 해당 안 함)

v2f 코퍼스에는 현행 판만 있어(판 표 242/242 현행, 판이 둘 이상인 규정 0) V1은 지금 0건이 정상이다.
옛 판이 코퍼스에 들어오면(평가셋 v3 등) 같은 규칙으로 잡힌다.
"""
from __future__ import annotations

import ast
import csv
from pathlib import Path

CATS = {
    "V1": "낡은 판: 상위 5에 정답 규정의 옛 판",
    "D1": "위임 미해결: 1위가 위임하는 원 규정",
    "O1": "다른 기관 출처: 1위가 다른 기관 규정",
    "P1": "순위 밀림: 1위가 같은 규정의 다른 부분",
    "P2": "순위 밀림: 1위가 같은 기관의 다른 규정",
    "M1": "놓침: 정답이 상위 10에 없음",
}


def item_meta(item: dict) -> dict:
    m = item.get("meta") or {}
    if isinstance(m, str):
        try:
            m = ast.literal_eval(m)
        except (ValueError, SyntaxError):
            m = {}
    return m if isinstance(m, dict) else {}


def version_map(path: Path) -> dict[str, tuple[str, bool]]:
    """문서 → (규정 키, 현행 여부). 판 표(data/v2/version_table.csv)."""
    out = {}
    if not path.exists():
        return out
    for r in csv.DictReader(path.open(encoding="utf-8-sig")):
        for d in (r.get("corpus_doc_ids") or "").split(";"):
            if d.strip():
                out[d.strip()] = (r["rule_key"], str(r.get("is_current")).lower() == "true")
    return out


def classify(row: dict, item: dict, org_of: dict[str, str], versions: dict | None = None) -> str:
    rank = row.get("rank")
    if rank == 1:
        return "OK"
    gold = item["doc_id"]
    top5 = row.get("top5_doc_ids") or []
    top1 = top5[0] if top5 else None
    versions = versions or {}
    gk = versions.get(gold, (None, True))[0]
    if gk and any(versions.get(d, (None, True)) == (gk, False) for d in top5 if d != gold):
        return "V1"
    if item.get("qtype") == "twohop" and top1 and top1 == item_meta(item).get("src_doc"):
        return "D1"
    if top1 and org_of.get(top1) and org_of.get(gold) and org_of[top1] != org_of[gold]:
        return "O1"
    if rank is not None and 2 <= rank <= 10:
        return "P1" if top1 == gold else "P2"
    return "M1"
