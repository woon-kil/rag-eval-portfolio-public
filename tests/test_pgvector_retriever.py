import numpy as np

from ragkit.retrieval import PgVectorRetriever


class FakeCur:
    def __init__(self, log): self.log = log
    def execute(self, sql, params): self.log.append((sql, params))
    def fetchall(self): return [("c2", "d1", "b", 0.1), ("c1", "d1", "a", 0.1)]


class FakeConn:
    def __init__(self): self.log = []
    def cursor(self): return FakeCur(self.log)
    def close(self): pass


def test_exact_search_with_tiebreak_and_vector_sha():
    conn = FakeConn()
    r = PgVectorRetriever("unused", "a04a7ff6011c", encode=lambda q: np.ones(4, dtype=np.float32) / 2, connect=lambda: conn)
    out = r.search("질문", 5)
    sql, params = conn.log[0]
    assert "FROM chunks_a04a7ff6011c" in sql and "ORDER BY d, chunk_id LIMIT" in sql and params[1] == 5
    assert "AS MATERIALIZED" in sql   # 없으면 HNSW 근사 스캔으로 바뀜(I-038)
    assert [c.chunk_id for c in out] == ["c2", "c1"] and abs(out[0].score - 0.9) < 1e-9
    assert len(r.query_vectors["질문"]) == 16


def test_rejects_bad_hash():
    import pytest
    with pytest.raises(ValueError):
        PgVectorRetriever("unused", "x; drop", encode=lambda q: None, connect=FakeConn)
