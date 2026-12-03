"""검색 지표(구간 기반 판정)와 쌍대 부트스트랩 신뢰구간."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Sequence

import numpy as np
from rapidfuzz import fuzz


# 판정 규칙 버전. 바꾸면 올리고 summary에 기록한다(이전 결과와 섞어 비교하지 않기 위해).
#  1: 부분 일치 점수 + 덮은 비율
#  2: + 근거의 숫자가 맞춘 구간에 그대로 있어야 함(I-041) — 청크 경계에서 잘린 숫자도 불일치로 봐 과잉 판정(h022)
#  3: 2와 같되, 청크 끝/시작에서 잘린 숫자는 남은 부분이 일치하면 인정(사용자 결정 R-046)
#  4: 3에 더해, 근거가 청크 경계에서 잘려 청크 시작(끝)에 근거의 뒷(앞)조각만 있는 경우 조각이 글자 그대로 일치하고
#     15글자 이상이며 참고 답의 숫자를 모두 담으면(답에 숫자가 없으면 조각이 근거의 절반 이상이면) 인정.
#     κ 50쌍에서 '사람은 답 있음·판정은 없음' 5건이 모두 이 경우(대체 기준 1회 조정, 사용자 결정 R-073)
JUDGE_VERSION = 4
MIN_FRAGMENT = 15

_NUM = re.compile(r"\d+(?:[.,]\d+)*")


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    doc_id: str
    text: str
    score: float = 0.0


def norm(text: str) -> str:
    """공백을 모두 지워 파서마다 다른 줄바꿈·띄어쓰기 차이를 흡수한다."""
    return re.sub(r"\s+", "", text)


def is_hit(chunk: RetrievedChunk, doc_id: str, evidence: str, threshold: float = 90.0,
           min_coverage: float = 0.8, answer: str | None = None) -> bool:
    """검색된 청크가 근거 문장을 담고 있는지 판정한다.

    - 문서 ID가 같아야 한다. 문서 단위로만 판정하면 같은 문서의 엉뚱한 청크도 정답으로 센다.
    - 근거 문장과 청크의 부분 일치 점수가 threshold 이상이어야 한다(청크 경계에서 잘린 경우 허용).
    - 일치한 구간이 근거 문장의 min_coverage 이상을 덮어야 한다. 이 조건이 없으면
      '30분 단위로' 같은 짧은 조각 청크도 정답이 되어, 청크를 잘게 자를수록 Recall이 부풀려진다.
    - 근거에서 맞춘 부분의 숫자가 청크의 맞춘 구간에 그대로 있어야 한다. 이 조건이 없으면
      '경영기획이사 | 112,809,000'에 '경영기획이사 | 111,803,000'이 90점으로 정답이 됐다(I-041).
    """
    if chunk.doc_id != doc_id:
        return False
    ev, tx = norm(evidence), norm(chunk.text)
    if not ev or not tx:
        return False
    if ev in tx:
        return True
    if answer is not None and _boundary_fragment_ok(ev, tx, answer):
        return True
    a = fuzz.partial_ratio_alignment(ev, tx)
    if a is None or a.score < threshold:
        return False
    covered = (a.src_end - a.src_start) / len(ev)
    if not (covered >= min_coverage and len(tx) >= min_coverage * len(ev)):
        return False
    span = tx[a.dest_start:a.dest_end]
    return all(_num_ok(n, span, a.dest_start == 0, a.dest_end == len(tx)) for n in _NUM.findall(ev[a.src_start:a.src_end]))


def _boundary_fragment_ok(ev: str, tx: str, answer: str) -> bool:
    """판정 v4: 청크가 근거의 뒷조각으로 시작하거나 앞조각으로 끝나는 경우(청크 경계에서 근거가 잘림)."""
    k_suf = next((k for k in range(len(ev) - 1, 0, -1) if tx.startswith(ev[-k:])), 0)
    k_pre = next((k for k in range(len(ev) - 1, 0, -1) if tx.endswith(ev[:k])), 0)
    frag = ev[-k_suf:] if k_suf >= k_pre and k_suf else (ev[:k_pre] if k_pre else "")
    if len(frag) < MIN_FRAGMENT:
        return False
    nums = _NUM.findall(norm(answer))
    return all(n in frag for n in nums) if nums else len(frag) >= 0.5 * len(ev)


def _num_ok(n: str, span: str, at_start: bool, at_end: bool) -> bool:
    """숫자 n이 구간에 그대로 있거나, 구간이 청크 끝(시작)에 닿아 n의 앞(뒤) 부분만 남은 경우 인정."""
    if n in span:
        return True
    if at_end and any(span.endswith(n[:k]) for k in range(1, len(n))):
        return True
    return at_start and any(span.startswith(n[k:]) for k in range(1, len(n)))


def first_hit_rank(results: Sequence[RetrievedChunk], doc_id: str, evidence: str, threshold: float = 90.0,
                   answer: str | None = None) -> int | None:
    """정답 청크의 1-based 순위. 없으면 None. answer를 주면 판정 v4의 경계 조각 규칙을 쓴다."""
    for rank, chunk in enumerate(results, start=1):
        if is_hit(chunk, doc_id, evidence, threshold, answer=answer):
            return rank
    return None


def hit_at_k(rank: int | None, k: int) -> int:
    return int(rank is not None and rank <= k)


def reciprocal_rank_at_k(rank: int | None, k: int) -> float:
    return 1.0 / rank if rank is not None and rank <= k else 0.0


def ndcg_at_k(rank: int | None, k: int) -> float:
    """정답이 하나인 경우의 nDCG@k (이상적 DCG = 1)."""
    return 1.0 / math.log2(rank + 1) if rank is not None and rank <= k else 0.0


@dataclass(frozen=True)
class CI:
    mean: float
    low: float
    high: float

    def excludes_zero(self) -> bool:
        return self.low > 0 or self.high < 0


def paired_bootstrap_ci(scores_a: Sequence[float], scores_b: Sequence[float], n: int = 1000,
                        seed: int = 0, alpha: float = 0.05) -> CI:
    """같은 질문에 대한 두 설정 점수의 차이(B - A)의 평균과 (1-alpha) 신뢰구간."""
    a, b = np.asarray(scores_a, dtype=float), np.asarray(scores_b, dtype=float)
    if a.shape != b.shape or a.size == 0:
        raise ValueError("두 점수 배열은 같은 길이(같은 질문 순서)여야 하고 비어 있으면 안 됨")
    d = b - a
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, d.size, size=(n, d.size))
    boots = d[idx].mean(axis=1)
    low, high = np.percentile(boots, [100 * alpha / 2, 100 * (1 - alpha / 2)])
    return CI(float(d.mean()), float(low), float(high))


def bootstrap_ci(scores: Sequence[float], n: int = 1000, seed: int = 0, alpha: float = 0.05) -> CI:
    """단일 설정 점수 평균의 신뢰구간(결과표의 Recall@5 옆에 표기)."""
    s = np.asarray(scores, dtype=float)
    if s.size == 0:
        raise ValueError("점수가 비어 있음")
    rng = np.random.default_rng(seed)
    boots = s[rng.integers(0, s.size, size=(n, s.size))].mean(axis=1)
    low, high = np.percentile(boots, [100 * alpha / 2, 100 * (1 - alpha / 2)])
    return CI(float(s.mean()), float(low), float(high))


def group_bootstrap_ci(scores: Sequence[float], groups: Sequence[str], n: int = 1000, seed: int = 0,
                       alpha: float = 0.05) -> CI:
    """묶음(같은 문서·같은 연결 덩어리) 단위로 다시 뽑는 부트스트랩. 묶음 안 문항이 서로 닮아
    문항 단위 구간이 좁게 나오는 것을 막는다(플랜 v2 '묶음 부트스트랩')."""
    if len(scores) != len(groups) or not scores:
        raise ValueError("점수와 묶음 수가 다르거나 비어 있음")
    by: dict[str, list[float]] = {}
    for s, g in zip(scores, groups):
        by.setdefault(g, []).append(float(s))
    keys = sorted(by)
    sums = np.array([sum(by[k]) for k in keys])
    cnts = np.array([len(by[k]) for k in keys])
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(keys), size=(n, len(keys)))
    boots = sums[idx].sum(axis=1) / cnts[idx].sum(axis=1)
    low, high = np.percentile(boots, [100 * alpha / 2, 100 * (1 - alpha / 2)])
    return CI(float(sums.sum() / cnts.sum()), float(low), float(high))
