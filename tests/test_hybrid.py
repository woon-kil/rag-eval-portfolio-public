from ragkit.metrics import RetrievedChunk
from ragkit.retrieval import BM25Index, HybridRetriever, KiwiBM25Retriever, rrf_fuse


def _rows():
    return [("c1", "d1", "출장비 지급 기준", "출장 비 지급 기준"),
            ("c2", "d1", "연봉 상한", "연봉 상한"),
            ("c3", "d2", "출장 명령", "출장 명령"),
            ("c4", "d2", "기타", "기타")]


def test_bm25_ranks_and_idf():
    r = KiwiBM25Retriever("", "", tokenize=lambda q: q, rows=_rows())
    out = r.search("출장 지급", 4)
    assert [c.chunk_id for c in out] == ["c1", "c3"]   # 지급(희귀어)을 가진 c1이 먼저, 매칭 없는 청크는 빠짐
    assert out[0].score > out[1].score > 0


def test_bm25_tie_broken_by_chunk_id_and_duplicate_query_tokens_once():
    idx = BM25Index(["b", "a"], [["x"], ["x"]])
    assert [i for i, _ in idx.top(["x"], 2)] == [1, 0]          # 같은 점수 → chunk_id 'a' 먼저
    assert idx.top(["x", "x"], 1)[0][1] == idx.top(["x"], 1)[0][1]


def test_rrf_and_hybrid():
    A = [RetrievedChunk(c, "d", "") for c in ("a", "b", "c")]
    B = [RetrievedChunk(c, "d", "") for c in ("c", "a", "z")]
    fused = rrf_fuse([A, B], k=60, top_n=3)
    assert [c.chunk_id for c in fused] == ["a", "c", "b"]

    class Fixed:
        def __init__(self, xs): self.xs = xs; self.calls = []
        def search(self, q, k): self.calls.append(k); return self.xs[:k]
    v, l = Fixed(A), Fixed(B)
    h = HybridRetriever(v, l, vector_candidates=2, lexical_candidates=3, rrf_k=60)
    assert [c.chunk_id for c in h.search("q", 2)] == ["a", "c"] and v.calls == [2] and l.calls == [3]


def test_bm25_idf_decides_order():
    # 흔한 x를 두 번 가진 c1보다 희귀한 y를 가진 c2가 위여야 한다(IDF 없으면 c1이 위)
    idx = BM25Index(["c1", "c2", "c3", "c4"], [["x", "x"], ["y"], ["x"], ["x"]])
    assert [idx.ids[i] for i, _ in idx.top(["x", "y"], 2)] == ["c2", "c1"]


def test_rerank_reorders_candidates_and_breaks_ties_by_id():
    from ragkit.retrieval import RerankRetriever

    class Fixed:
        def __init__(self): self.calls = []
        def search(self, q, k):
            self.calls.append(k)
            return [RetrievedChunk(c, "d", t) for c, t in (("a", "x"), ("b", "yy"), ("c", "zzz"), ("d", "yy"))][:k]
    base = Fixed()
    r = RerankRetriever(base, lambda q, ts: [len(t) for t in ts], candidates=4)
    assert [c.chunk_id for c in r.search("q", 3)] == ["c", "b", "d"] and base.calls == [4]
