"""P-018: 질문마다 특정 문서를 검색에서 빼는 기능."""
import json

import numpy as np

from ragkit.evalset import EvalItem, load_evalset, save_evalset
from ragkit.metrics import RetrievedChunk
from ragkit.retrieval import (BM25Index, HybridRetriever, InMemoryLexicalRetriever, KiwiBM25Retriever,
                              PgVectorRetriever, RerankRetriever, search_excluding)

CH = [RetrievedChunk("a1", "A", "여비 숙박비 상한", 0), RetrievedChunk("b1", "B", "여비 숙박비 상한 금액", 0),
      RetrievedChunk("c1", "C", "보수 지급일", 0)]


def test_inmemory_excludes_doc_and_default_unchanged():
    r = InMemoryLexicalRetriever(CH)
    full = [c.doc_id for c in r.search("숙박비 상한", 5)]
    assert set(full) == {"A", "B"}
    assert [c.doc_id for c in r.search("숙박비 상한", 5, ("B",))] == ["A"]
    assert [c.doc_id for c in r.search("숙박비 상한", 5)] == full     # 상태가 남지 않음


def test_kiwi_bm25_excludes():
    rows = [(c.chunk_id, c.doc_id, c.text, c.text) for c in CH]
    r = KiwiBM25Retriever("x", "a04a7ff6011c", tokenize=lambda q: q, rows=rows)
    assert {c.doc_id for c in r.search("숙박비 상한", 5)} == {"A", "B"}
    assert {c.doc_id for c in r.search("숙박비 상한", 5, ["A"])} == {"B"}
    # 빼도 k개를 채움(뺀 문서 몫을 다른 문서로)
    idx = BM25Index(["x", "y", "z"], [["가"], ["가"], ["가"]])
    assert [i for i, _ in idx.top(["가"], 2, {0})] == [1, 2]


class FakeCur:
    def __init__(self, log): self.log = log
    def execute(self, sql, params): self.log.append((sql, params))
    def fetchall(self): return []


class FakeConn:
    def __init__(self): self.log = []
    def cursor(self): return FakeCur(self.log)
    def close(self): pass


def test_pgvector_sql_only_changes_when_excluding():
    conn = FakeConn()
    r = PgVectorRetriever("u", "a04a7ff6011c", encode=lambda q: np.ones(4, dtype=np.float32) / 2, connect=lambda: conn)
    r.search("q", 5)
    r.search("q", 5, ("B", "A"))
    plain, excl = conn.log
    assert "WHERE" not in plain[0] and len(plain[1]) == 2
    assert "WHERE doc_id <> ALL(%s)" in excl[0] and "AS MATERIALIZED" in excl[0]
    assert excl[1][1] == ["A", "B"] and excl[1][2] == 5


class TwoArg:
    """exclude를 모르는 예전 검색기."""
    name = "old"
    def search(self, query, k): return CH[:k]


def test_wrappers_pass_exclude_and_keep_old_retrievers_working():
    lex = InMemoryLexicalRetriever(CH)
    h = HybridRetriever(lex, lex, 5, 5)
    assert "B" not in {c.doc_id for c in h.search("숙박비 상한", 5, ("B",))}
    rr = RerankRetriever(lex, lambda q, t: [len(x) for x in t], 5)
    assert "B" not in {c.doc_id for c in rr.search("숙박비 상한", 5, ("B",))}
    assert len(search_excluding(TwoArg(), "q", 2)) == 2            # 빈 exclude면 2인자 호출
    assert len(HybridRetriever(TwoArg(), TwoArg(), 3, 3).search("q", 3)) == 3


def test_evalset_roundtrip_keeps_v1_format(tmp_path):
    a = EvalItem("q1", "질문", "A", "근거", "답", "fact", "dev", "human")
    b = EvalItem("q2", "질문", None, None, "문서에 없음", "unanswerable", "dev", "human", exclude_docs=["T"])
    p = tmp_path / "e.jsonl"
    save_evalset([a, b], p)
    rows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]
    assert "exclude_docs" not in rows[0] and rows[1]["exclude_docs"] == ["T"]
    got = load_evalset(p)
    assert got[0].exclude_docs == () and got[1].exclude_docs == ("T",)


def test_v2_types_and_meta_roundtrip(tmp_path):
    import pytest
    from ragkit.evalset import EvalSetError
    n = EvalItem("n1", "질문", None, None, "제공된 규정에는 답이 없습니다.", "notarget", "holdout", "claude_draft",
                 exclude_docs=("T",), meta={"from_twohop": "W1"})
    t = EvalItem("t1", "질문", "D", "근거", "답", "twohop", "test", "human", meta={"src_doc": "S", "group": "g1"})
    assert not n.answerable and t.answerable
    p = tmp_path / "e.jsonl"
    save_evalset([n, t], p)
    got = load_evalset(p)
    assert got[0].meta == {"from_twohop": "W1"} and got[1].meta["group"] == "g1"
    bad = tmp_path / "b.jsonl"
    bad.write_text(json.dumps({"q_id": "x", "question": "q", "doc_id": None, "evidence": None, "answer": "a",
                               "qtype": "notarget", "split": "dev", "source": "human"}) + "\n", encoding="utf-8")
    with pytest.raises(EvalSetError):
        load_evalset(bad)                      # 뺄 규정도 자연 결측 표시도 없는 notarget은 거부
