import pytest

from ragkit.chunking import chunk_document, chunk_fixed

CFG = {"chunking": {"strategy": "fixed", "size_chars": 10, "overlap_chars": 3, "header_prefix": False}}


def test_fixed_windows_overlap_and_cover_text():
    text = "가나다라마바사아자차카타파하" * 2   # 28자
    cs = chunk_fixed("d", text, 10, 3)
    assert [c.meta["start"] for c in cs] == [0, 7, 14, 21]
    assert all(len(c.text) <= 10 for c in cs)
    assert cs[0].text[-3:] == cs[1].text[:3]            # 3자 겹침
    assert cs[-1].meta["end"] == len(text)               # 끝까지 덮음
    assert [c.ord for c in cs] == list(range(len(cs)))


def test_chunk_ids_are_deterministic_and_depend_on_content():
    a = chunk_document("d", "본문 " * 20, CFG)
    b = chunk_document("d", "본문 " * 20, CFG)
    c = chunk_document("d2", "본문 " * 20, CFG)
    assert [x.chunk_id for x in a] == [x.chunk_id for x in b]
    assert {x.chunk_id for x in a}.isdisjoint({x.chunk_id for x in c})


def test_blank_windows_skipped_and_bad_params_rejected():
    assert chunk_fixed("d", "   \n   ", 10, 3) == []
    with pytest.raises(ValueError):
        chunk_fixed("d", "abc", 10, 10)
    with pytest.raises(NotImplementedError):
        chunk_document("d", "abc", {"chunking": {"strategy": "semantic", "size_chars": 10, "overlap_chars": 0}})


MD = """1. 인사규정

제1장 총칙

제1조(목적) 이 규정은 공단 직원의 인사를 정한다.

제2조(정의) 이 규정에서 쓰는 용어는 다음과 같다.

1. "임용"이란 채용을 말한다.

2. "직위"란 직무를 말한다.

제2장 보수

제3조(수당) ① 수당은 매월 준다.

② 출장비는 1일 2만원이다.

[별표 1] 직급별 연봉표

| 직급 | 상한 | 하한 |
| --- | --- | --- |
| 1급 | 100 | 70 |
| 2급 | 90 | 60 |
| 3급 | 80 | 50 |"""


def test_structure_keeps_articles_and_tables_whole_with_prefix():
    from ragkit.chunking import chunk_structure
    cs = chunk_structure("d", MD, 120, prefix="공단 인사규정")
    texts = [c.text for c in cs]
    # 조문은 쪼개지지 않고, 장·별표에서 새 청크가 시작
    assert any("제2조(정의)" in t and "2. \"직위\"란 직무를 말한다." in t for t in texts)
    assert any(t.startswith("[공단 인사규정 > 제2장 보수 > 제3조(수당)]") for t in texts)
    assert any(t.startswith("[공단 인사규정 > 제1장 총칙 > 제1조(목적)]") for t in texts)
    tab = [t for t in texts if "| 1급 | 100 | 70 |" in t]
    assert tab and tab[0].startswith("[공단 인사규정 > [별표 1] 직급별 연봉표]")
    assert all(len(t) - c.meta["prefix_chars"] <= 120 for t, c in zip(texts, cs))


def test_structure_splits_big_table_repeating_header():
    from ragkit.chunking import chunk_structure
    rows = "\n".join(f"| {i}급 | {i*1000} | {i*500} |" for i in range(1, 30))
    md = "[별표 2] 표\n\n| 직급 | 상한 | 하한 |\n| --- | --- | --- |\n" + rows
    cs = chunk_structure("d", md, 150)
    tables = [c.text for c in cs if "| --- |" in c.text]
    assert len(tables) >= 3 and all(t.split("\n")[0] == "| 직급 | 상한 | 하한 |" or "| 직급 | 상한 | 하한 |" in t for t in tables)
    joined = "\n".join(c.text for c in cs)
    assert all(f"| {i}급 |" in joined for i in range(1, 30))


def test_flatten_tables():
    from ragkit.chunking import flatten_tables
    assert flatten_tables("앞\n| a | b |\n| --- | --- |\n| 1 |  |\n뒤") == "앞\na b\n1\n뒤"
