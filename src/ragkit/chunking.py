"""청킹. index_hash의 코드 지문에 포함된다(config.code_fingerprint의 chunk*.py).

fixed(E0 기준선): 문서 Markdown 전체를 size_chars 글자 창으로 자르고 overlap_chars만큼 겹친다.
문단·표 경계를 고려하지 않는다.

structure(E2): 문서를 구조 단위(조문 하나 = 조 제목 줄 + 딸린 항·호, 표 하나, 그 밖의 문단)로 나눈 뒤
size_chars를 넘지 않게 앞에서부터 이어 붙인다. 단위 하나가 size_chars보다 크면 조문은 항(①②…)·호(1. 2.…) 줄 단위로,
표는 행 단위로(머리 행을 조각마다 반복) 나누고, 그래도 긴 줄은 글자 창으로 자른다. 장(제N장)·별표·별지·부칙
머리에서는 새 청크를 시작한다. 겹침은 두지 않는다(단위 경계에서 자르므로).
header_prefix(E2): 청크 앞에 "[기관 규정명 > 장 > 조 제목·별표 제목]" 한 줄을 붙인다(임베딩이 기관·위치를 보게).

flatten_tables(E1 참고 행, R-081): 표 Markdown을 셀 글자를 공백으로 이은 줄로 바꿔 '단순 텍스트 추출'을 흉내 낸다
(같은 파서 출력에서 표 구조만 지움).

chunk_id는 (doc_id, 순번, 본문)의 해시라 같은 입력이면 항상 같다.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    ord: int
    text: str
    meta: dict = field(default_factory=dict, compare=False, hash=False)


def make_chunk_id(doc_id: str, ord_: int, text: str) -> str:
    return hashlib.sha256(f"{doc_id}\x1f{ord_}\x1f{text}".encode()).hexdigest()[:20]


def chunk_fixed(doc_id: str, text: str, size: int, overlap: int) -> list[Chunk]:
    if size <= 0 or not 0 <= overlap < size:
        raise ValueError("size > 0, 0 <= overlap < size 이어야 함")
    step = size - overlap
    out: list[Chunk] = []
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        body = text[start:end].strip()
        if body:
            out.append(Chunk(make_chunk_id(doc_id, len(out), body), doc_id, len(out), body,
                             {"start": start, "end": end}))
        if end == len(text):
            break
        start += step
    return out


_SEP = re.compile(r"^\|\s*:?-{3}")


def flatten_tables(markdown: str) -> str:
    """표 줄('| a | b |')을 'a b'로, 구분 줄('| --- |')은 지운다. 표가 아닌 줄은 그대로."""
    out = []
    for line in markdown.split("\n"):
        s = line.strip()
        if s.startswith("|") and s.endswith("|"):
            if _SEP.match(s):
                continue
            cells = [c.strip() for c in s.strip("|").split("|")]
            line = " ".join(c for c in cells if c)
        out.append(line)
    return "\n".join(out)


_CHAPTER = re.compile(r"^(제\s*\d+\s*장|부\s*칙)")
_ANNEX = re.compile(r"^\[?\s*(별\s*표|별\s*지)")
_ARTICLE = re.compile(r"^제\s*\d+\s*조(의\s*\d+)?\s*\(")
_SUBITEM = re.compile(r"^([①-⑳]|\d+\.\s|[가-하]\.\s)")


@dataclass
class _Unit:
    text: str
    kind: str            # article | table | para | heading
    context: str         # 머리글용 위치(장 > 조 제목·별표 제목)
    breaks: bool = False  # 이 단위에서 새 청크 시작


def _blocks(markdown: str) -> list[str]:
    """빈 줄로 나뉜 문단. 연속한 표 줄은 한 블록."""
    blocks, cur, in_table = [], [], False
    for line in markdown.split("\n"):
        is_t = line.strip().startswith("|")
        if not line.strip():
            if cur and not in_table:
                blocks.append("\n".join(cur)); cur = []
            continue
        if cur and is_t != in_table:
            blocks.append("\n".join(cur)); cur = []
        cur.append(line)
        in_table = is_t
    if cur:
        blocks.append("\n".join(cur))
    return blocks


def _units(markdown: str) -> list[_Unit]:
    units: list[_Unit] = []
    chapter, place = "", ""
    art: list[str] | None = None

    def close_art() -> None:
        nonlocal art
        if art:
            units.append(_Unit("\n\n".join(art), "article", " > ".join(x for x in (chapter, place) if x)))
        art = None

    for b in _blocks(markdown):
        first = b.split("\n", 1)[0].strip()
        if b.startswith("|"):
            close_art()
            units.append(_Unit(b, "table", " > ".join(x for x in (chapter, place) if x)))
            continue
        if _CHAPTER.match(first) or _ANNEX.match(first):
            close_art()
            if _CHAPTER.match(first):
                chapter, place = first[:40], ""
            else:                       # 별표·별지는 장 밖의 독립 부분
                chapter, place = "", first[:60]
            units.append(_Unit(b, "heading", " > ".join(x for x in (chapter, place) if x), breaks=True))
            continue
        if _ARTICLE.match(first):
            close_art()
            m = re.match(r"^(제\s*\d+\s*조(의\s*\d+)?\s*\([^)]*\))", first)
            place = (m.group(1) if m else first[:30])
            art = [b]
            continue
        if art is not None and (_SUBITEM.match(first) or len(first) < 200):
            art.append(b)
            continue
        close_art()
        units.append(_Unit(b, "para", " > ".join(x for x in (chapter, place) if x)))
    close_art()
    return units


def _split_big(u: _Unit, size: int) -> list[_Unit]:
    if len(u.text) <= size:
        return [u]
    if u.kind == "table":
        lines = u.text.split("\n")
        head = lines[:2] if len(lines) > 1 and _SEP.match(lines[1].strip()) else lines[:1]
        body = lines[len(head):]
        parts, cur = [], list(head)
        for ln in body:
            if len("\n".join(cur + [ln])) > size and len(cur) > len(head):
                parts.append("\n".join(cur)); cur = list(head)
            cur.append(ln)
        parts.append("\n".join(cur))
        pieces = parts
    else:
        paras = u.text.split("\n\n") if u.kind == "article" else u.text.split("\n")
        pieces, cur = [], ""
        for p in paras:
            cand = f"{cur}\n\n{p}" if cur else p
            if len(cand) > size and cur:
                pieces.append(cur); cur = p
            else:
                cur = cand
        if cur:
            pieces.append(cur)
    out = []
    for p in pieces:
        if len(p) <= size:
            out.append(_Unit(p, u.kind, u.context))
        else:       # 한 줄(한 행)이 size보다 긴 경우: 글자 창
            out += [_Unit(p[i:i + size], u.kind, u.context) for i in range(0, len(p), size)]
    out[0].breaks = u.breaks
    return out


def chunk_structure(doc_id: str, markdown: str, size: int, prefix: str | None = None) -> list[Chunk]:
    units = [s for u in _units(markdown) for s in _split_big(u, size)]
    groups: list[list[_Unit]] = []
    for u in units:
        if groups and not u.breaks and sum(len(x.text) + 2 for x in groups[-1]) + len(u.text) <= size:
            groups[-1].append(u)
        else:
            groups.append([u])
    out: list[Chunk] = []
    for g in groups:
        body = "\n\n".join(x.text for x in g).strip()
        if not body:
            continue
        ctx = next((x.context for x in g if x.kind != "heading" and x.context), "") or next((x.context for x in g if x.context), "")
        head = ""
        if prefix is not None:
            head = "[" + " > ".join(x for x in (prefix, ctx) if x) + "]\n"
        text = head + body
        out.append(Chunk(make_chunk_id(doc_id, len(out), text), doc_id, len(out), text,
                         {"units": len(g), "kinds": sorted({x.kind for x in g}), "prefix_chars": len(head)}))
    return out


def chunk_document(doc_id: str, markdown: str, cfg: dict, title: str | None = None) -> list[Chunk]:
    c = cfg["chunking"]
    strategy = c.get("strategy", "fixed")
    if strategy == "fixed":
        if c.get("header_prefix"):
            raise NotImplementedError("header_prefix는 structure 전략에서만")
        return chunk_fixed(doc_id, markdown, int(c["size_chars"]), int(c["overlap_chars"]))
    if strategy == "structure":
        return chunk_structure(doc_id, markdown, int(c["size_chars"]), (title or doc_id) if c.get("header_prefix") else None)
    raise NotImplementedError(f"청킹 전략 미구현: {strategy}")
