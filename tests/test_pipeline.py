import json
import shutil
from pathlib import Path

import pytest

from ragkit.compare import compare, main as compare_main
from ragkit.metrics import RetrievedChunk
from ragkit.retrieval import InMemoryLexicalRetriever, rrf_fuse
from ragkit.runner import run
from ragkit.store import chunk_table_name, create_index_tables_sql

ROOT = Path(__file__).resolve().parents[1]


def test_rrf_prefers_items_ranked_high_in_both():
    a = [RetrievedChunk("x", "d", ""), RetrievedChunk("y", "d", ""), RetrievedChunk("z", "d", "")]
    b = [RetrievedChunk("y", "d", ""), RetrievedChunk("z", "d", ""), RetrievedChunk("x", "d", "")]
    fused = rrf_fuse([a, b], k=60)
    assert fused[0].chunk_id == "y"


def test_inmemory_retriever_ranks_matching_chunk_first():
    chunks = [RetrievedChunk("1", "d", "연가는 반일 단위로 사용"), RetrievedChunk("2", "d", "숙박비 상한")]
    top = InMemoryLexicalRetriever(chunks).search("연가 반일 단위", 5)
    assert top[0].chunk_id == "1"


def test_smoke_run_writes_results_and_is_reproducible(tmp_path):
    out1 = run(ROOT / "configs/exp_00_smoke.yaml", "dev", tmp_path / "r1")
    out2 = run(ROOT / "configs/exp_00_smoke.yaml", "dev", tmp_path / "r2")
    s1 = json.loads((out1 / "summary.json").read_text(encoding="utf-8"))
    s2 = json.loads((out2 / "summary.json").read_text(encoding="utf-8"))
    # P1 판정 기준: 같은 설정을 2회 실행하면 검색 지표가 완전히 같아야 한다
    assert s1["metrics"] == s2["metrics"]
    assert s1["run_hash"] == out1.name.split("_")[0]
    assert s1["metrics"]["n"] == 3                      # dev 4문항 중 무답 1개 제외
    recs = [json.loads(l) for l in (out1 / "retrieval.jsonl").read_text(encoding="utf-8").splitlines() if l]
    by_q = {r["q_id"]: r for r in recs}
    assert by_q["q002"]["rank"] == 1                    # 어휘가 겹치는 질문은 BM25로 찾음
    assert by_q["q001"]["rank"] is None                 # '부산'↔'광역시'는 어휘 검색으로 못 찾음(벡터 검색이 필요한 이유)


def test_compare_same_run_is_no_difference(tmp_path):
    out = run(ROOT / "configs/exp_00_smoke.yaml", "dev", tmp_path)
    ci = compare(out, out)
    assert ci.mean == 0 and ci.low <= 0 <= ci.high
    assert compare_main([str(out), str(out)]) == 0


def test_compare_gate_fails_on_clear_regression(tmp_path):
    out = run(ROOT / "configs/exp_00_smoke.yaml", "dev", tmp_path / "a")
    worse = tmp_path / "b"
    shutil.copytree(out, worse)
    n = 40
    for d, val in ((out, 1), (worse, 0)):
        lines = [json.dumps({"q_id": f"q{i}", "hit@5": val, "rr@10": val, "ndcg@10": val}) for i in range(n)]
        (d / "retrieval.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert compare_main([str(out), str(worse)]) == 1


def test_compare_refuses_different_evalsets(tmp_path):
    out = run(ROOT / "configs/exp_00_smoke.yaml", "dev", tmp_path / "a")
    other = tmp_path / "b"
    shutil.copytree(out, other)
    s = json.loads((other / "summary.json").read_text(encoding="utf-8"))
    s["evalset_sha"] = "different"
    (other / "summary.json").write_text(json.dumps(s), encoding="utf-8")
    with pytest.raises(ValueError):
        compare(out, other)


def test_index_table_ddl_is_versioned_and_safe():
    sql = create_index_tables_sql("a1b2c3d4e5f6")
    assert "chunks_a1b2c3d4e5f6" in sql and "vector(1024)" in sql and "hnsw" in sql
    assert "to_tsvector('simple'" in sql
    with pytest.raises(ValueError):
        chunk_table_name("x; DROP TABLE documents")
