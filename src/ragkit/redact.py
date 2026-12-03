"""평가셋 원문 가리기·복원(I-073, P8 재현).

평가셋 v2에는 규정 원문 줄(근거·출발 문장·보조 줄, 일부 답)이 들어 있어 그대로 커밋할 수 없다.
원문과 겹치는 부분을 '문서 ID + 위치'로 바꾼 공개본을 커밋하고, 재현하는 사람은 같은 원문을 받아 색인을 만든 뒤
그 위치로 글자를 다시 채운다. 복원한 파일의 sha256이 공개용 잠금 값과 같아야 평가에 쓴다.

위치 기준: 색인 청크(chunks.jsonl)에서 다시 만든 문서 줄(gold_validity.index_lines)을 공백 없이 이어 붙인 문자열 W[doc].
조각 형식: 글자 그대로인 문자열, 또는 {"d": 문서, "o": W 안 시작, "n": 길이, "ws": [[원래 문자열 안 위치, 공백 글자], ...]}.
공백은 W에 없으므로 따로 기록해 원래 문자열을 글자 하나 다르지 않게 되살린다.
"""
from __future__ import annotations

import re
from typing import Iterable

MIN_LEN = 20          # 이 길이(공백 제외) 이상 원문과 같으면 위치로 바꾼다(훅은 30자 창으로 검사)
_WS = re.compile(r"\s")


def whole_texts(lines: dict[str, list[str]]) -> dict[str, str]:
    return {d: "".join(re.sub(r"\s+", "", x) for x in ls) for d, ls in lines.items()}


def _longest(n: str, i: int, w: str) -> tuple[int, int]:
    """n[i:]의 앞부분 중 w에 들어 있는 가장 긴 길이와 위치(길이가 MIN_LEN 미만이면 (0,-1))."""
    if n[i:i + MIN_LEN] not in w or len(n) - i < MIN_LEN:
        return 0, -1
    lo, hi = MIN_LEN, len(n) - i
    while lo < hi:                       # 부분 문자열 포함은 길이에 단조(짧으면 더 잘 들어감)
        mid = (lo + hi + 1) // 2
        if n[i:i + mid] in w:
            lo = mid
        else:
            hi = mid - 1
    return lo, w.find(n[i:i + lo])


def redact(text: str, docs: Iterable[str], W: dict[str, str]) -> str | dict:
    """text에서 docs 원문과 MIN_LEN자 이상 같은 부분을 위치로 바꾼다. 바꿀 것이 없으면 text 그대로."""
    if not text:
        return text
    pos = [k for k, ch in enumerate(text) if not _WS.match(ch)]      # 공백 아닌 글자의 원래 위치
    n = "".join(text[k] for k in pos)
    docs = [d for d in dict.fromkeys(docs) if d in W]
    pieces, lit_start, i = [], 0, 0
    while i < len(n):
        best = (0, -1, None)
        for d in docs:
            L, o = _longest(n, i, W[d])
            if L > best[0]:
                best = (L, o, d)
        L, o, d = best
        if L >= MIN_LEN:
            a, b = pos[i], pos[i + L - 1] + 1
            if a > lit_start:
                pieces.append(text[lit_start:a])
            pieces.append({"d": d, "o": o, "n": L, "ws": [[k - a, text[k]] for k in range(a, b) if _WS.match(text[k])]})
            lit_start, i = b, i + L
        else:
            i += 1
    if not any(isinstance(p, dict) for p in pieces):
        return text
    if lit_start < len(text):
        pieces.append(text[lit_start:])
    return {"pieces": pieces}


def restore(v, W: dict[str, str]):
    if not isinstance(v, dict) or "pieces" not in v:
        return v
    out = []
    for p in v["pieces"]:
        if isinstance(p, str):
            out.append(p)
            continue
        core = list(W[p["d"]][p["o"]:p["o"] + p["n"]])
        if len(core) != p["n"]:
            raise ValueError(f"원문 위치가 문서 길이를 넘음: {p['d']}")
        s = []
        for k, ch in sorted(p["ws"]):                 # 원래 위치 순서대로 공백을 끼워 넣음
            while len(s) < k:
                s.append(core.pop(0))
            s.append(ch)
        s.extend(core)
        out.append("".join(s))
    return "".join(out)
