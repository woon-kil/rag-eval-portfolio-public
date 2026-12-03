"""판정 기준 계산: 파싱 품질(P1)과 채점·판정 신뢰도(P2).

- teds: 표 구조+내용 유사도(PubTabNet의 TEDS 정의). 셀 위치 비교와 달리 열 하나가
  밀려도 전체가 0이 되지 않고, 병합·누락 셀을 편집 거리로 반영한다.
- numeric_token_recall: 금액·날짜·조문 번호 같은 숫자 토큰의 정확 일치 재현율.
  "80,000"이 "80 000 ,"으로 깨지면 TEDS는 조금만 떨어지지만 이 값은 크게 떨어진다.
- text_similarity: 공백을 정규화한 문자 단위 편집 거리 유사도(텍스트 회수율 판정용).
- cohen_kappa: 우연 일치를 보정한 일치도. 단순 일치율은 정답 비율(기저율)에 속는다.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Hashable, Sequence

from apted import APTED, Config
from rapidfuzz.distance import Levenshtein


# ---------------------------------------------------------------- 표 파싱

def parse_markdown_table(md: str) -> list[list[str]]:
    """Markdown 표를 셀 배열로 바꾼다. 구분선(| --- |)은 건너뛰고, \\| 는 글자 |로 되돌린다."""
    rows: list[list[str]] = []
    for line in md.strip().splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.replace("\\|", "|").strip() for c in re.split(r"(?<!\\)\|", line.strip("|"))]
        if any(cells) and all(re.fullmatch(r":?-{3,}:?", c) for c in cells if c):  # 빈 칸뿐인 행은 구분선이 아님
            continue
        rows.append(cells)
    return rows


# ---------------------------------------------------------------- TEDS

class _Node:
    __slots__ = ("tag", "content", "children")

    def __init__(self, tag: str, content: str = "", children: list["_Node"] | None = None):
        self.tag, self.content, self.children = tag, content, children or []

    def count(self) -> int:
        return 1 + sum(c.count() for c in self.children)


class _TedsConfig(Config):
    def rename(self, a: _Node, b: _Node) -> float:
        if a.tag != b.tag:
            return 1.0
        if a.tag == "td":
            return Levenshtein.normalized_distance(a.content, b.content)
        return 0.0

    def children(self, node: _Node) -> list[_Node]:
        return node.children


def _tree(rows: list[list[str]]) -> _Node:
    return _Node("table", children=[_Node("tr", children=[_Node("td", re.sub(r"\s+", " ", c).strip()) for c in r]) for r in rows])


def teds(gold: list[list[str]] | str, pred: list[list[str]] | str) -> float:
    """TEDS = 1 - 트리 편집 거리 / 큰 쪽 트리의 노드 수. 1이면 완전 일치."""
    g = parse_markdown_table(gold) if isinstance(gold, str) else gold
    p = parse_markdown_table(pred) if isinstance(pred, str) else pred
    tg, tp = _tree(g), _tree(p)
    n = max(tg.count(), tp.count())
    dist = APTED(tg, tp, _TedsConfig()).compute_edit_distance()
    return 1.0 - dist / n


# ---------------------------------------------------------------- 숫자 토큰

_NUM = re.compile(r"\d[\d,.:/\-]*\d|\d")


def numeric_tokens(text: str) -> Counter:
    """숫자 토큰: 80,000 / 2026-11-25 / 07:30 / 3.5 처럼 구분 기호를 포함한 덩어리."""
    return Counter(_NUM.findall(text))


def numeric_token_recall(gold: str, pred: str) -> float | None:
    """정답의 숫자 토큰 중 예측에 그대로 있는 비율. 정답에 숫자가 없으면 None."""
    g, p = numeric_tokens(gold), numeric_tokens(pred)
    total = sum(g.values())
    if total == 0:
        return None
    return sum((g & p).values()) / total


# ---------------------------------------------------------------- 텍스트

def text_similarity(gold: str, pred: str) -> float:
    """공백을 모두 제거한 뒤의 문자 단위 편집 거리 유사도(0~1)."""
    a, b = re.sub(r"\s+", "", gold), re.sub(r"\s+", "", pred)
    if not a and not b:
        return 1.0
    return 1.0 - Levenshtein.normalized_distance(a, b)


# ---------------------------------------------------------------- 일치도

def cohen_kappa(a: Sequence[Hashable], b: Sequence[Hashable]) -> float:
    """Cohen's κ = (관측 일치 - 우연 일치) / (1 - 우연 일치).

    두 판정자가 한 가지 값만 쓴 경우처럼 우연 일치가 1이면 정의되지 않아 nan을 돌려준다.
    """
    if len(a) != len(b) or not a:
        raise ValueError("두 판정 목록은 같은 길이여야 하고 비어 있으면 안 됨")
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb.get(k, 0) for k in ca) / (n * n)
    if math.isclose(pe, 1.0):
        return float("nan")
    return (po - pe) / (1 - pe)


def agreement(a: Sequence[Hashable], b: Sequence[Hashable]) -> float:
    """단순 일치율(보고용). 판정에는 cohen_kappa를 쓴다."""
    if len(a) != len(b) or not a:
        raise ValueError("두 판정 목록은 같은 길이여야 하고 비어 있으면 안 됨")
    return sum(x == y for x, y in zip(a, b)) / len(a)
