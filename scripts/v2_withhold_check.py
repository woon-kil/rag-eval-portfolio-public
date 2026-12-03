"""P-018 참조 대상 없음(문항별 제외) — 같은 기관 겹침 확인 화면 만들기.

두 단계 문항의 대상 규정을 검색에서 빼도, 같은 기관의 다른 규정에 답이 남아 있으면 '참조 대상 없음'
문항으로 쓸 수 없다. 자동 대조(data/v2/work/notarget/withhold/overlap.json)에서 같은 기관 문서와
겹침이 0.6 이상인 문항만 사람에게 보여 주고 "남은 문장으로 질문에 답할 수 있나"를 예/아니오로 받는다.

입력(모두 gitignore): overlap.json, human_qa.json(사람 문항 질문·답), 두 단계 쓰기 화면 데이터.
출력: data/v2/work/notarget/withhold/check/index.html
원문 줄은 이 파일에 넣지 않는다(코퍼스 파생물 커밋 금지).
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import v2_twohop_review as TR  # noqa: E402
import v2_twohop_write as TW  # noqa: E402

INDEX_V2F = ROOT / "data" / "index" / "9c6962076c81"
WORK = ROOT / "data" / "v2" / "work" / "notarget" / "withhold"
THRESHOLD = 0.6          # P-018 결정 때 정한 기준(같은 기관 겹침 0.6 이상만 사람 확인)
FAKE = {"W063-1"}        # v2f 재연결(같은 규정 본문 판)이라 생긴 가짜 겹침 — 대상 문서 자체와 같은 규정


def lines_v2f(with_chunk: bool = False):
    """문서별 줄 목록. with_chunk면 줄마다 그 줄이 든 청크 번호(문서 안 순서)도 돌려준다."""
    by = defaultdict(list)
    for raw in (INDEX_V2F / "chunks.jsonl").open(encoding="utf-8"):
        c = json.loads(raw)
        by[c["doc_id"]].append(c)
    out, owner = {}, {}
    for d, cs in by.items():
        ls, ow = [], []
        for n, c in enumerate(sorted(cs, key=lambda c: c["ord"])):
            body = c["text"][c["meta"].get("prefix_chars", 0):]
            # 깨진 글자 U+FFFD(I-070)는 게시 서버가 받지 않아 □로 표시(v2_twohop_write.doc_lines와 같음)
            got = [x.strip().replace("\ufffd", "\u25a1") for x in body.split("\n") if x.strip()]
            ls += got
            ow += [n] * len(got)
        out[d], owner[d] = ls, ow
    return (out, owner) if with_chunk else out


def bigrams(s: str) -> set[str]:
    s = re.sub(r"\s", "", s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


def candidates(L, T, org: str, tgt_doc: str, tgt_line: str, answer: str, k: int = 3):
    """같은 기관 남은 문서 줄 중 대상 줄과 가장 비슷한 k줄. 답 글자가 든 줄은 앞으로."""
    a, ans = bigrams(tgt_line[:200]), re.sub(r"\s", "", answer)
    out = []
    for d, (o, t) in T.items():
        if d == tgt_doc or d not in L or o != org:
            continue
        for j, x in enumerate(L[d]):
            if len(x) < 6:
                continue
            sc = len(a & bigrams(x)) / max(1, len(a))
            if len(ans) >= 2 and ans in re.sub(r"\s", "", x):
                sc += 1.0
            out.append((sc, d, j))
    out.sort(key=lambda r: (-r[0], r[1], r[2]))
    return out[:k]


def data() -> dict:
    ov = json.loads((WORK / "overlap.json").read_text(encoding="utf-8"))
    hq = json.loads((WORK / "human_qa.json").read_text(encoding="utf-8"))
    claude = {x["key"]: x for x in TR.data()["items"]}
    L, OW = lines_v2f(with_chunk=True)
    T = TW.titles()
    v2f = {ln.strip() for ln in (ROOT / "data/manifests/corpus_v2f.txt").read_text().splitlines() if ln.startswith("lawgo")}
    items, docs = [], {}
    for x in sorted(ov, key=lambda r: r["key"]):
        if not (x["same_org"] and x["score"] >= THRESHOLD) or x["key"] in FAKE:
            continue
        assert x["tgt_doc"] in v2f, x["key"]
        qa = claude.get(x["key"]) or hq[x["key"]]
        org = T[x["tgt_doc"]][0]
        cands = candidates(L, T, org, x["tgt_doc"], x["line"], qa["answer"])
        for _, d, _ in cands:
            docs[d] = L[d]
        items.append({"key": x["key"], "org": org, "q": qa["q"], "answer": qa["answer"],
                      "tgt_title": T[x["tgt_doc"]][1], "tgt_line": x["line"],
                      "cands": [{"doc": d, "title": T[d][1], "i": j, "line": L[d][j],
                                 # 시스템이 실제로 읽는 단위: 이 줄이 든 청크의 줄 번호 범위
                                 "chunk": [k for k, n in enumerate(OW[d]) if n == OW[d][j]]} for _, d, j in cands]})
    return {"items": items, "docs": docs}


def build() -> Path:
    D = data()
    html = (ROOT / "scripts" / "withhold_check_template.html").read_text(encoding="utf-8")
    html = html.replace("/*DATA*/", json.dumps(D, ensure_ascii=False).replace("</", "<\\/"))
    out = WORK / "check" / "index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    print(f"{len(D['items'])}문항 → {out}")
    return out


if __name__ == "__main__":
    build()
