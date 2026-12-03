"""정답 유효성 점검(플랜 v2 '측정 스냅샷과 정답 유효성 점검').

문서가 바뀌었을 때 각 문항의 정답 근거 문장이 새 버전 문서에 아직 있는지 확인해, 사라진 문항을 '만료'로
표시한다(사람이 다시 확인). 비교는 공백을 무시한 글자 일치: 근거 문장이 문서의 한 줄과 같거나, 문서 전체
글자에 그대로 들어 있으면 '있음'.

확인하는 근거:
- evidence(답 줄): 답이 있는 문항 전부
- meta.aux_evidence(보조 줄, P-012): 있으면 함께
- meta.src_line(두 단계 출발 문장): 있으면 함께 — 출발 문장이 사라지면 '넘긴다'는 전제가 깨짐
답 없음·참조 대상 없음 문항은 근거가 없어 '점검 대상 아님'으로 둔다(참조 대상 없음은 뺄 문서가 코퍼스에 있는지만 본다).

    PYTHONPATH=src python -m ragkit.gold_validity --evalset <jsonl> --index <data/index/HASH>
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable

from .evalset import EvalItem, load_evalset

_WS = re.compile(r"\s+")


def _n(s: str) -> str:
    return _WS.sub("", s)


class DocText:
    """문서별 줄(공백 제거)과 전체 글자. 줄 단위 일치를 먼저 보고, 표 행처럼 줄이 나뉜 경우를 위해 전체 글자 포함도 본다."""

    def __init__(self, lines: dict[str, list[str]]):
        self.lines = {d: {_n(x) for x in ls if x.strip()} for d, ls in lines.items()}
        self.whole = {d: "".join(_n(x) for x in ls) for d, ls in lines.items()}

    def has_doc(self, doc: str) -> bool:
        return doc in self.lines

    def contains(self, doc: str, sentence: str) -> bool:
        s = _n(sentence)
        return bool(s) and (s in self.lines.get(doc, ()) or s in self.whole.get(doc, ""))


def check(items: Iterable[EvalItem], docs: DocText) -> list[dict]:
    out = []
    for i in items:
        r = {"q_id": i.q_id, "qtype": i.qtype, "split": i.split}
        if not i.answerable:
            missing = [d for d in i.exclude_docs if not docs.has_doc(d)]
            r["status"] = "점검 대상 아님" if not missing else "만료"
            if missing:
                r["why"] = ["뺄 대상 문서가 코퍼스에 없음"]
            out.append(r)
            continue
        why = []
        if not docs.has_doc(i.doc_id):
            why.append("근거 문서가 코퍼스에 없음")
        else:
            if not docs.contains(i.doc_id, i.evidence):
                why.append("답 줄이 없음")
            for a in i.meta.get("aux_evidence", []):
                if not docs.contains(i.doc_id, a):
                    why.append("보조 줄이 없음")
        src = i.meta.get("src_doc")
        if i.meta.get("src_line") and src:
            if not docs.has_doc(src):
                why.append("출발 문서가 코퍼스에 없음")
            elif not docs.contains(src, i.meta["src_line"]):
                why.append("출발 문장이 없음")
        r["status"] = "만료" if why else "유효"
        if why:
            r["why"] = why
        out.append(r)
    return out


def index_lines(index_dir: Path) -> dict[str, list[str]]:
    """색인 청크(chunks.jsonl)에서 문서별 본문 줄을 다시 만든다(청크 머리말 prefix_chars는 뺌)."""
    by = defaultdict(list)
    for raw in (index_dir / "chunks.jsonl").open(encoding="utf-8"):
        c = json.loads(raw)
        by[c["doc_id"]].append(c)
    out = {}
    for d, cs in by.items():
        ls = []
        for c in sorted(cs, key=lambda c: c["ord"]):
            body = c["text"][c["meta"].get("prefix_chars", 0):]
            ls += [x.strip().replace("\ufffd", "\u25a1") for x in body.split("\n") if x.strip()]
        out[d] = ls
    return out


def summary(res: list[dict]) -> dict:
    return {"n": len(res), "status": dict(Counter(r["status"] for r in res)),
            "expired": [r["q_id"] for r in res if r["status"] == "만료"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--evalset", required=True)
    ap.add_argument("--index", required=True, help="data/index/<HASH> (chunks.jsonl이 있는 폴더)")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    res = check(load_evalset(a.evalset), DocText(index_lines(Path(a.index))))
    s = summary(res)
    print(json.dumps(s, ensure_ascii=False))
    if a.out:
        Path(a.out).write_text(json.dumps({"summary": s, "items": res}, ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if s["expired"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
