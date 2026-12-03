"""기관 인식과 기관 필터(E5, 플랜 v2 P7).

질문에서 기관 이름을 찾아, 그 기관의 문서만 검색하도록 다른 기관 문서를 검색에서 뺀다.
- 기관 목록: 코퍼스 문서의 기관(manifests/*.csv의 org). 띄어쓰기·(주)·㈜·주식회사 무시하고 비교.
- 인식: 정규화한 질문 안에 정규화한 기관 이름이 들어 있으면 그 기관. 여럿이면 가장 긴 이름.
  못 찾으면 필터를 걸지 않는다(전체 검색) — 틀린 기관으로 거르는 것보다 안전.
- 필터: 문항에 이미 있는 exclude_docs(참조 대상 없음)와 합쳐 검색기에 넘긴다(색인은 그대로).
"""
from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Sequence

from .metrics import RetrievedChunk
from .retrieval import Retriever, search_excluding

_NORM = re.compile(r"\s|\(주\)|㈜|주식회사")


def norm_org(s: str) -> str:
    return _NORM.sub("", s or "")


def doc_orgs(base_dir: Path, doc_ids: Sequence[str]) -> dict[str, str]:
    """코퍼스 문서 → 기관. 매니페스트 CSV를 이름순으로 읽고 처음 나온 값을 쓴다."""
    want, out = set(doc_ids), {}
    for p in sorted((base_dir / "data" / "manifests").glob("*.csv")):
        with p.open(encoding="utf-8") as f:
            for r in csv.DictReader(f):
                d = r.get("doc_id")
                if d in want and d not in out and r.get("org"):
                    out[d] = r["org"]
    missing = want - set(out)
    if missing:
        raise ValueError(f"기관을 모르는 문서 {len(missing)}개: {sorted(missing)[:3]}")
    return out


class OrgRecognizer:
    def __init__(self, orgs: Sequence[str]):
        # 같은 정규화 이름이 여러 표기로 있으면 하나로(예: '코레일네트웍스㈜'·'코레일네트웍스(주)')
        self.by_norm: dict[str, str] = {}
        for o in sorted(set(orgs)):
            self.by_norm.setdefault(norm_org(o), o)
        self.keys = sorted(self.by_norm, key=lambda k: (-len(k), k))

    def __call__(self, question: str) -> str | None:
        q = norm_org(question)
        for k in self.keys:
            if k and k in q:
                return self.by_norm[k]
        return None


class OrgFilterRetriever:
    """질문의 기관을 알아내 다른 기관 문서를 뺀 채 검색한다. 인식 결과는 last_org에 남긴다(평가용)."""

    def __init__(self, base: Retriever, org_of_doc: dict[str, str]):
        self.base = base
        self.org_of_doc = org_of_doc
        self.recognize = OrgRecognizer(list(org_of_doc.values()))
        self.docs_by_org: dict[str, set[str]] = {}
        for d, o in org_of_doc.items():
            self.docs_by_org.setdefault(norm_org(o), set()).add(d)
        self.name = f"orgfilter({getattr(base, 'name', 'base')})"
        self.query_vectors = getattr(base, "query_vectors", {})
        self.last_org: dict[str, str | None] = {}

    def search(self, query: str, k: int, exclude: Sequence[str] = ()) -> list[RetrievedChunk]:
        org = self.recognize(query)
        self.last_org[query] = org
        ex = set(exclude)
        if org is not None:
            keep = self.docs_by_org[norm_org(org)]
            ex |= {d for d in self.org_of_doc if d not in keep}
        return search_excluding(self.base, query, k, sorted(ex))

    def close(self) -> None:
        if hasattr(self.base, "close"):
            self.base.close()
