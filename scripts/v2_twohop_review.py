"""두 단계 질문 Claude 초안 검수 화면(P6, R-149).

입력: data/v2/work/twohop/draft/drafts.json (초안), 아래 FIXES·SKIPS(사람 문항 수정안·건너뛰기 권장).
출력: data/v2/work/twohop/review/index.html (원문 줄 포함, 커밋 안 함).
    python scripts/v2_twohop_review.py build
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "data/v2/work/twohop"
TEMPLATE = ROOT / "scripts/twohop_review_template.html"

# 사람이 쓴 문항의 작은 수정안(질문 오타·근거 줄)
FIXES = [
    {"key": "W040-1", "kind": "fix", "src_i": 51, "tgt_i": 48,
     "q": "한국문화예술위원회 자체성과급 중 종합실적평가급은 언제 지급하나?", "answer": "매년 12월",
     "note": "사람이 쓴 질문의 오타('중합실적평가급')만 고침"},
    {"key": "W051-1", "kind": "fix", "src_i": 150, "tgt_i": 108,
     "q": "한국여성과학기술인육성재단 실장급 직원이 서울로 출장갈 경우 가능한 숙박비는 얼마인가?",
     "answer": "실비로 받되 상한 100,000원", "note": "사람이 쓴 질문 그대로, 근거 줄을 머리 행에서 '실장(급)' 행으로 바꾸고 답을 정확히 함"},
]
# 초안을 쓰지 않고 건너뛰기를 권하는 쌍(사유)
SKIPS = [
    {"key": "W003-1", "reason": "대상 규정(건축시설물 유지보수규정)에 출발 문장이 넘긴 '수목 벌채' 내용이 없음(점검 항목에 '철도수목'만 있음)"},
    {"key": "W053-1", "reason": "출발 문장이 '회계규정에 특별히 정한 것을 제외하고는 이 지침에 따른다'는 예외 문장이라 넘기는 내용이 특정되지 않음"},
    {"key": "W058-1", "reason": "출발 문장이 이미 '감사위원회에 보고한다'는 답을 말하고 있고, 대상 조항은 보고 항목 목록이라 한 줄로 답하는 질문이 안 됨"},
    {"key": "W064-1", "reason": "출발 문장은 '인사규정 제38조제2항 휴직자는 제외'인데, 그 휴직의 종류가 여러 줄 목록이라 한 줄 근거 질문이 안 됨"},
    {"key": "W067-1", "reason": "대상 규정(보수규정)에 시간외근무수당 지급 기준이 없음(수당 종류에 이름만 있음)"},
    {"key": "W046-1", "reason": "참고: 사람이 쓴 W046(수습 3개월)은 답이 출발 규정(취업규칙 제8조)에 이미 있어 이번 초안(징계부가금)으로 바꿈", "info": True},
]
KIND = {"redo": "다시 쓰기", "new": "새 쌍", "second": "2번째 질문", "fix": "사람 문항 수정안"}


def data() -> dict:
    s = (WORK / "index.html").read_text(encoding="utf-8")
    m = re.search(r'<script id="data" type="application/json">(.*?)</script>', s, re.S)
    D = json.loads(m.group(1).replace("<\\/", "</"))
    items = {x["id"]: x for x in D["items"]}
    drafts = json.loads((WORK / "draft/drafts.json").read_text(encoding="utf-8")) + FIXES
    out = []
    for d in drafts:
        it = items[d["key"].split("-")[0]]
        src, tgt = D["docs"][it["src"]], D["docs"][it["tgt"]]
        out.append({"key": d["key"], "kind": KIND[d["kind"]], "org": it["org"], "src_title": it["src_title"],
                    "tgt_title": it["tgt_title"], "src_line": src[d["src_i"]], "tgt_line": tgt[d["tgt_i"]],
                    "src_i": d["src_i"], "tgt_i": d["tgt_i"], "q": d["q"], "answer": d["answer"],
                    "note": d.get("note", ""), "src_doc": it["src"], "tgt_doc": it["tgt"]})
    out.sort(key=lambda x: x["key"])
    skips = [{"key": k["key"], "org": items[k["key"][:4]]["org"], "src_title": items[k["key"][:4]]["src_title"],
              "tgt_title": items[k["key"][:4]]["tgt_title"], "reason": k["reason"], "info": k.get("info", False)}
             for k in SKIPS]
    used = {x["src_doc"] for x in out} | {x["tgt_doc"] for x in out}
    return {"items": out, "skips": skips, "docs": {k: D["docs"][k] for k in sorted(used)}}


def build() -> Path:
    d = data()
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*DATA*/", json.dumps(d, ensure_ascii=False).replace("</", "<\\/"))
    out = WORK / "review/index.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "build":
        o = build()
        print(o.relative_to(ROOT), f"{o.stat().st_size / 1e3:.0f} KB")
    else:
        print(__doc__)
