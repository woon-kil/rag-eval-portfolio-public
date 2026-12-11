"""데모 출처 표시(R-102): 조문 위치, 인용 번호, PDF 페이지 대조, 요청 제한."""
from ragkit.demo import RateLimiter, chunk_body, chunk_location, cited_numbers, find_pages, norm, page_label


def test_location_from_prefix():
    t = "[국가철도공단 보수규정 > 제3장 수당 > 제12조(시간외근무수당)]\n제12조 ..."
    assert chunk_location(t) == "제3장 수당 > 제12조(시간외근무수당)"
    assert chunk_body(t) == "제12조 ..."
    assert chunk_location("[국가철도공단 보수규정]\n개정 2020") == ""      # 머리글만
    assert chunk_location("머리글 없음") == ""


def test_cited_numbers_in_range_and_order():
    assert cited_numbers("답 [2] 그리고 [1][2], [7]은 범위 밖", 5) == [2, 1]
    assert cited_numbers("문서에 없음", 5) == []


def test_find_pages_tolerates_spacing_and_table_marks():
    pages = [norm("제1조(목적) 이 규정은 공단 직원의 보수에 관한 사항을 정함을 목적으로 한다."),
             norm("제2조(정의) 이 규정에서 쓰는 말의 뜻은\n다음과 같다. 1. 직원이란"),
             norm("| 구분 | 금액 |\n| 1급 | 100,000원 |")]
    assert find_pages("제2조(정의)  이 규정에서 쓰는 말의 뜻은 다음과 같다.", pages) == (2, 2)
    assert find_pages("| 구분 | 금액 |\n|---|---|\n| 1급 | 100,000원 |", pages) == (3, 3)
    assert find_pages("제1조(목적) 이 규정은 공단 직원의 보수에 관한 사항을 정함을 목적으로 한다. "
                      "제2조(정의) 이 규정에서 쓰는 말의 뜻은 다음과 같다.", pages) == (1, 2)
    assert find_pages("전혀 다른 내용의 문장이 여기에 있다", pages) is None
    assert find_pages("짧음", pages) is None
    assert page_label((3, 3)) == "3쪽" and page_label((1, 2)) == "1~2쪽" and page_label(None) == ""


def test_rate_limiter_per_key_window():
    rl = RateLimiter(per_min=2)
    assert rl.allow("a", 0) and rl.allow("a", 1) and not rl.allow("a", 2)
    assert rl.allow("b", 2)                 # 다른 IP는 따로
    assert rl.allow("a", 61)                # 1분 지나면 다시


def test_device_override_keeps_index_hash(monkeypatch):
    """데모가 장치만 바꿔도 같은 인덱스 테이블을 쓴다(설정을 고치면 index_hash가 바뀌어 테이블을 못 찾음)."""
    from ragkit import runner
    from ragkit.config import index_hash, load_config
    cfg = load_config(runner.Path(__file__).parents[1] / "configs/exp_e4_rerank.yaml")
    seen = {}
    monkeypatch.setattr(runner, "make_encoder", lambda m, d, *a: seen.setdefault("enc", d))
    monkeypatch.setattr(runner, "make_reranker", lambda m, d, *a: (seen.setdefault("rr", d), "r" * 12))
    monkeypatch.setattr(runner, "PgVectorRetriever", lambda dsn, h, enc: seen.setdefault("vec_hash", h) and type("V", (), {"name": "v"})())
    monkeypatch.setattr(runner, "KiwiBM25Retriever", lambda dsn, h: seen.setdefault("bm_hash", h))
    monkeypatch.setattr(runner, "HybridRetriever", lambda *a: type("H", (), {"name": "h"})())
    monkeypatch.setattr("ragkit.store.dsn_from_env", lambda p: "dsn")
    before = index_hash(cfg)
    runner.build_retriever(cfg, runner.Path("."), device="cpu", rerank_device="cuda")
    assert seen["enc"] == "cpu" and seen["rr"] == "cuda"
    assert seen["vec_hash"] == seen["bm_hash"] == before == index_hash(cfg)


def test_location_label_marks_chunks_not_starting_at_article():
    from ragkit.demo import location_label
    aligned = "[기관 취업규칙 > 제 5 장 임 금 > 제28조(임금)]\n제 5 장 임 금\n\n제28조(임금) 직원의 연봉은 …"
    assert location_label(aligned) == "제 5 장 임 금 > 제28조(임금)"
    front = "[기관 수당지급규칙 > 제1조(목적)]\n수당지급규칙\n\n제정 1998. 4. 8.\n\n제1조(목적) 이 규칙은 …"
    assert location_label(front) == "제1조(목적) 포함"          # 첫머리에서 시작한 청크(I-067)
    assert location_label("[기관 규정]\n개정 2020") == ""


def test_location_label_ignores_spacing_differences():
    from ragkit.demo import location_label
    t = "[기관 보수규정 > 제 8 장 퇴 직 금 > 제47조(명예퇴직수당)]\n제8장 퇴직금\n\n제47조(명예퇴직수당) …"
    assert location_label(t) == "제 8 장 퇴 직 금 > 제47조(명예퇴직수당)"


def test_code_status_flags_restart_only_when_commits_differ():
    from ragkit.demo import code_status
    assert code_status("aaa", "aaa")["restart_needed"] is False
    assert code_status("aaa", "bbb")["restart_needed"] is True
    assert code_status(None, "bbb")["restart_needed"] is False      # git 없음: 알 수 없으면 경고하지 않음


def test_preload_fixes_code_at_start(tmp_path, monkeypatch):
    # P-020: 시작 때 읽어 둔 뒤에는 파일이 바뀌어도(=git pull) 실행 중 코드가 바뀌지 않아야 한다
    import importlib
    import sys
    from ragkit.demo import preload_ragkit
    assert preload_ragkit() == []
    names = {m for m in sys.modules if m.startswith("ragkit.")}
    for want in ("ragkit.runner", "ragkit.metrics", "ragkit.generation", "ragkit.retrieval", "ragkit.orgs"):
        assert want in names
    before = sys.modules["ragkit.runner"]
    assert importlib.import_module("ragkit.runner") is before      # 다시 import해도 같은(시작 때) 모듈


def test_code_status_ignores_commits_without_code_change():
    from ragkit.demo import code_status, code_changed, git_head
    assert code_status("aaa", "bbb", lambda a, b: False)["restart_needed"] is False
    assert code_status("aaa", "bbb", lambda a, b: True)["restart_needed"] is True
    head = git_head()
    if head:
        assert code_changed(head, head) is False
