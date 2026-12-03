"""P1 파싱 품질 측정 규칙(정답 gold-v1 대비). 결과를 보기 전에 고정했다(R-035).

판정 단위: 형식별(HWP·HWPX·PDF 각각, 사람 결정 2026-11-26 "형식별로 따로"). 그 형식의 1순위 파서가
세 기준을 모두 넘어야 통과: 텍스트 유사도 평균 ≥ 0.95, 표 TEDS 평균 ≥ 0.85, 숫자 토큰 재현율 ≥ 0.98.

정답 쪽 ↔ 파서 출력 구간 맞추기
1. 파서가 모든 블록에 쪽 번호를 주면(PDF) 그 쪽의 블록만 쓴다.
2. 아니면(HWP·HWPX) 공백 제거·NFKC 정규화 문자열에서 정답 쪽의 첫 ANCHOR자와 끝 ANCHOR자를
   퍼지 검색(rapidfuzz partial_ratio, 점수 ≥ MIN_ANCHOR_SCORE)으로 찾고 그 사이를 쪽 구간으로 본다.
   끝 앵커는 [시작점 + 정답 길이의 절반, 시작점 + 정답 길이의 2배 + ANCHOR) 안에서 찾는다
   (같은 문장이 쪽 안에 되풀이될 때 앞쪽에 잘못 붙지 않게). 못 찾으면 '정렬 실패'로 세 지표 모두 0.
3. 표는 구간과 겹치는 파서 표만 후보로 하고, 쪽을 넘는 표는 구간 안에 절반 이상 들어온 행만 남긴다.
   빈 행(글자 없음)은 위치를 알 수 없으므로, 남긴 행 사이와 표 끝(표의 첫·끝 글자 행이 남았을 때)에 있으면 남긴다.
   정답 표마다 남은 후보 중 TEDS가 가장 높은 것과 짝짓는다(한 후보는 한 번만). 짝이 없으면 0.

지표(계산은 ragkit.quality)
- 텍스트 유사도: 쪽 구간 전체(표는 행 단위로 칸을 공백으로 이은 글)의 정규화 문자 편집 거리 유사도. 쪽 평균.
- 표 TEDS: 정답 표 하나당 한 값. 정답 표 전체 평균.
- 숫자 토큰: 정답 숫자 토큰 중 구간에 그대로 있는 비율. 형식 전체 토큰으로 합산(micro).
정규화: NFKC(｢→「 같은 호환 문자 통일), Markdown 표 기호 제거. 공백은 텍스트 유사도에서만 제거한다.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from . import quality

ANCHOR = 30
MIN_ANCHOR_SCORE = 80.0
THRESHOLDS = {"text_similarity": 0.95, "teds": 0.85, "numeric_recall": 0.98}


# ---------------------------------------------------------------- 정규화

def nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


def table_rows(md: str) -> list[list[str]]:
    return [[nfkc(c) for c in r] for r in quality.parse_markdown_table(md)]


def plain(md: str) -> str:
    """Markdown(문단+표)을 평문으로. 표는 행마다 칸을 공백으로 이어 한 줄."""
    out, buf = [], []
    for line in nfkc(md).splitlines():
        if line.strip().startswith("|"):
            buf.append(line)
            continue
        if buf:
            out += [" ".join(c for c in r if c) for r in quality.parse_markdown_table("\n".join(buf))]
            buf = []
        out.append(re.sub(r"^#+\s*", "", line))
    if buf:
        out += [" ".join(c for c in r if c) for r in quality.parse_markdown_table("\n".join(buf))]
    return "\n".join(out)


def gold_tables(md: str) -> list[list[list[str]]]:
    tables, buf = [], []
    for line in md.splitlines() + [""]:
        if line.strip().startswith("|"):
            buf.append(line)
        elif buf:
            tables.append(table_rows("\n".join(buf)))
            buf = []
    return tables


# ---------------------------------------------------------------- 파서 출력 구조

@dataclass
class Segment:
    """파서 출력의 평문 조각. 표의 행 하나 또는 문단 하나."""
    text: str
    table: int | None = None    # 표 블록 번호
    row: int | None = None


@dataclass
class DocText:
    segments: list[Segment]
    tables: list[list[list[str]]]
    original: str = ""
    norm: str = ""
    norm_to_orig: list[int] = field(default_factory=list)
    seg_of_norm: list[int] = field(default_factory=list)


def build_doc(blocks: list[tuple[str, str]]) -> DocText:
    """blocks: (종류 'table'|'text', 내용) 목록. 표 내용은 Markdown 표."""
    segs, tables = [], []
    for kind, text in blocks:
        if kind == "table":
            rows = table_rows(text)
            for ri, r in enumerate(rows):
                segs.append(Segment(" ".join(c for c in r if c), len(tables), ri))
            tables.append(rows)
        else:
            segs.append(Segment(plain(text)))
    d = DocText(segs, tables)
    parts, n2o, son, pos = [], [], [], 0
    for si, s in enumerate(segs):
        t = s.text + "\n"
        for k, ch in enumerate(t):
            if not ch.isspace():
                n2o.append(pos + k)
                son.append(si)
        parts.append(t)
        pos += len(t)
    d.original = "".join(parts)
    d.norm = "".join(d.original[i] for i in n2o)
    d.norm_to_orig, d.seg_of_norm = n2o, son
    return d


def squash(s: str) -> str:
    return re.sub(r"\s+", "", s)


# ---------------------------------------------------------------- 구간 맞추기

def align(gold_norm: str, doc: DocText) -> tuple[int, int] | None:
    """정답(공백 제거) 쪽이 doc.norm의 어느 [시작, 끝)인지. 못 찾으면 None."""
    if not gold_norm or not doc.norm:
        return None
    k = min(ANCHOR, len(gold_norm))
    head, tail = gold_norm[:k], gold_norm[-k:]
    a = fuzz.partial_ratio_alignment(head, doc.norm)
    if a is None or a.score < MIN_ANCHOR_SCORE:
        return None
    start = a.dest_start
    window_start = start + max(0, len(gold_norm) // 2 - k)
    window_end = min(len(doc.norm), start + 2 * len(gold_norm) + k)
    b = fuzz.partial_ratio_alignment(tail, doc.norm[window_start:window_end])
    if b is None or b.score < MIN_ANCHOR_SCORE:
        return None
    end = window_start + b.dest_end
    return (start, end) if end > start else None


def span_content(doc: DocText, start: int, end: int) -> tuple[str, list[list[list[str]]]]:
    """구간의 원문(공백 유지)과 구간 안의 표(쪽을 넘는 표는 절반 이상 들어온 행만)."""
    text = doc.original[doc.norm_to_orig[start]: doc.norm_to_orig[end - 1] + 1]
    inside: dict[int, int] = {}
    total: dict[int, int] = {}
    for i, si in enumerate(doc.seg_of_norm):
        total[si] = total.get(si, 0) + 1
        if start <= i < end:
            inside[si] = inside.get(si, 0) + 1
    keep: dict[int, list[int]] = {}
    for si, n in inside.items():
        s = doc.segments[si]
        if s.table is not None and n * 2 >= total[si]:
            keep.setdefault(s.table, []).append(s.row)
    tables = []
    for t, rows in sorted(keep.items()):
        nonempty = [s.row for s in doc.segments if s.table == t and s.text.strip()]
        lo, hi = min(rows), max(rows)
        if lo == nonempty[0]:
            lo = 0
        if hi == nonempty[-1]:
            hi = len(doc.tables[t]) - 1
        tables.append(doc.tables[t][lo:hi + 1])
    return text, tables


# ---------------------------------------------------------------- 쪽 측정

@dataclass
class PageScore:
    key: str
    ext: str
    aligned: bool
    text_similarity: float
    teds: list[float]
    num_found: int
    num_total: int


def match_tables(gold: list[list[list[str]]], pred: list[list[list[str]]]) -> list[float]:
    used: set[int] = set()
    scores = []
    for g in gold:
        best, bi = 0.0, None
        for i, p in enumerate(pred):
            if i in used:
                continue
            s = quality.teds(g, p)
            if s > best:
                best, bi = s, i
        if bi is not None:
            used.add(bi)
        scores.append(best)
    return scores


def score_page(key: str, ext: str, gold_md: str, pred_text: str | None,
               pred_tables: list[list[list[str]]]) -> PageScore:
    g_plain = plain(gold_md)
    g_tables = gold_tables(gold_md)
    g_nums = quality.numeric_tokens(g_plain)
    n_total = sum(g_nums.values())
    if pred_text is None:
        return PageScore(key, ext, False, 0.0, [0.0] * len(g_tables), 0, n_total)
    p_nums = quality.numeric_tokens(pred_text)
    return PageScore(key, ext, True, quality.text_similarity(g_plain, pred_text),
                     match_tables(g_tables, pred_tables), sum((g_nums & p_nums).values()), n_total)


def score_page_from_doc(key: str, ext: str, gold_md: str, doc: DocText) -> PageScore:
    span = align(squash(plain(gold_md)), doc)
    if span is None:
        return score_page(key, ext, gold_md, None, [])
    text, tables = span_content(doc, *span)
    return score_page(key, ext, gold_md, text, tables)


def aggregate(pages: list[PageScore]) -> dict:
    """형식별 집계와 판정."""
    out = {}
    for ext in sorted({p.ext for p in pages}):
        ps = [p for p in pages if p.ext == ext]
        teds_all = [t for p in ps for t in p.teds]
        nt = sum(p.num_total for p in ps)
        m = {
            "pages": len(ps),
            "align_failed": sum(not p.aligned for p in ps),
            "text_similarity": sum(p.text_similarity for p in ps) / len(ps),
            "teds": sum(teds_all) / len(teds_all) if teds_all else None,
            "gold_tables": len(teds_all),
            "numeric_recall": sum(p.num_found for p in ps) / nt if nt else None,
            "numeric_tokens": nt,
        }
        m["pass"] = {k: (m[k] is not None and m[k] >= v) for k, v in THRESHOLDS.items()}
        m["passed"] = all(m["pass"].values())
        out[ext] = m
    return out
