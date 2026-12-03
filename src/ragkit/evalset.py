"""평가셋 형식과 검증.

정답은 청킹과 무관하게 '문서 ID + 근거 문장(원문 인용) + 모범 답변'으로 저장한다.
청크 ID를 정답으로 쓰면 파싱·청킹을 바꾸는 순간 비교가 불가능해진다.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

QTYPES = {"fact", "table", "multi_chunk", "cross_org", "unanswerable",
          "twohop", "notarget", "revision"}            # v2: 두 단계·참조 대상 없음·개정 추적
NO_ANSWER_TYPES = {"unanswerable", "notarget"}         # 정답이 '제공된 규정에 없음'인 종류
SPLITS = {"dev", "holdout", "test"}                    # holdout은 v2부터
SOURCES = {"human", "synthetic", "claude_draft"}       # claude_draft: Claude가 쓰고 사람이 검수(v2)


@dataclass(frozen=True)
class EvalItem:
    q_id: str
    question: str
    doc_id: str | None      # 답이 없는 질문은 None
    evidence: str | None    # 원문 근거 문장(그대로 인용). 답이 없는 질문은 None
    answer: str             # 모범 답변. 답이 없으면 "문서에 없음"
    qtype: str
    split: str
    source: str
    # 이 질문을 평가할 때만 검색에서 뺄 문서 ID(P-018 참조 대상 없음: 사람이 확인한 대상 규정을 뺌)
    exclude_docs: tuple[str, ...] = field(default=())
    # v2 부가 정보(출발 규정·묶음·보조 근거·옛 값·검수 결과 등). v1 문항은 비어 있고 파일에도 쓰지 않음.
    meta: dict = field(default_factory=dict, compare=False, hash=False)

    def __post_init__(self) -> None:
        if not isinstance(self.exclude_docs, tuple):
            object.__setattr__(self, "exclude_docs", tuple(self.exclude_docs))

    @property
    def answerable(self) -> bool:
        return self.qtype not in NO_ANSWER_TYPES


class EvalSetError(ValueError):
    pass


def _validate(item: EvalItem, line_no: int) -> None:
    where = f"{line_no}행({item.q_id})"
    if item.qtype not in QTYPES:
        raise EvalSetError(f"{where}: qtype '{item.qtype}'는 {sorted(QTYPES)} 중 하나여야 함")
    if item.split not in SPLITS:
        raise EvalSetError(f"{where}: split '{item.split}'는 dev/test 중 하나여야 함")
    if item.source not in SOURCES:
        raise EvalSetError(f"{where}: source '{item.source}'는 human/synthetic 중 하나여야 함")
    if item.answerable and not (item.doc_id and item.evidence):
        raise EvalSetError(f"{where}: 답이 있는 질문은 doc_id와 evidence가 필요함")
    if not item.answerable and (item.doc_id or item.evidence):
        raise EvalSetError(f"{where}: {item.qtype} 질문에는 doc_id/evidence를 비워야 함")
    if item.qtype == "notarget" and not (item.exclude_docs or item.meta.get("natural")):
        raise EvalSetError(f"{where}: notarget 질문은 exclude_docs(뺄 대상 규정)가 있거나 자연 결측(meta.natural)이어야 함")


def load_evalset(path: str | Path, split: str | None = None) -> list[EvalItem]:
    items: list[EvalItem] = []
    seen: set[str] = set()
    for line_no, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        raw = json.loads(line)
        try:
            item = EvalItem(**raw)
        except TypeError as exc:
            raise EvalSetError(f"{line_no}행: 필드 오류 {exc}") from exc
        _validate(item, line_no)
        if item.q_id in seen:
            raise EvalSetError(f"{line_no}행: q_id 중복 {item.q_id}")
        seen.add(item.q_id)
        if split is None or item.split == split:
            items.append(item)
    return items


def save_evalset(items: list[EvalItem], path: str | Path) -> None:
    def row(i: EvalItem) -> dict:
        d = asdict(i)
        if d["exclude_docs"]:
            d["exclude_docs"] = list(d["exclude_docs"])
        else:
            del d["exclude_docs"]   # 비어 있으면 쓰지 않음: v1 평가셋 파일이 그대로 유지됨
        if not d["meta"]:
            del d["meta"]
        return d
    lines = [json.dumps(row(i), ensure_ascii=False) for i in items]
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _tokens(text: str) -> set[str]:
    # 형태소 분석 없이 쓰는 근사치: 2글자 이상 한글·영숫자 덩어리. P2에서 Kiwi로 교체 가능.
    return {t for t in re.findall(r"[가-힣A-Za-z0-9]{2,}", text.lower())}


def lexical_overlap(question: str, evidence: str) -> float:
    """질문 토큰 중 근거 문장에도 있는 비율. 높을수록 BM25에 유리한 '베낀 질문'이다."""
    q = _tokens(question)
    if not q:
        return 0.0
    return len(q & _tokens(evidence)) / len(q)


def rewrite_candidates(items: list[EvalItem], top_ratio: float = 0.2) -> list[tuple[str, float]]:
    """합성 질문 중 어휘 겹침 상위 top_ratio를 재작성 후보로 돌려준다."""
    scored = [(i.q_id, lexical_overlap(i.question, i.evidence or "")) for i in items if i.source == "synthetic" and i.answerable]
    scored.sort(key=lambda x: x[1], reverse=True)
    k = int(round(len(scored) * top_ratio))
    return scored[:k]


def composition_report(items: list[EvalItem]) -> dict:
    """P2 판정 기준(표 질문 ≥25%, 무답 약 10%, 사람/합성 비율) 점검용 요약."""
    n = len(items) or 1
    by_type = Counter(i.qtype for i in items)
    return {
        "total": len(items),
        "by_split": dict(Counter(i.split for i in items)),
        "by_source": dict(Counter(i.source for i in items)),
        "by_qtype": dict(by_type),
        "table_ratio": round(by_type.get("table", 0) / n, 3),
        "unanswerable_ratio": round(by_type.get("unanswerable", 0) / n, 3),
    }
