from ragkit import parse_eval as PE

GOLD = """제2조(정의) 이 규정에서 사용하는 용어의 뜻은 다음과 같다.

| 직급 | 금액 |
| --- | --- |
| 1급 | 80,000원 |
| 2급 | 70,000원 |

제3조(지급) 여비는 출장 종료 후 14일 이내에 지급한다."""


def _doc(extra_before=True, broken=False):
    blocks = []
    if extra_before:
        blocks += [("text", "제1조(목적) 이 규정은 여비 지급 기준을 정한다. 제2조(정의) 다른 문서의 같은 머리말")] * 2
    blocks += [("text", "제2조(정의) 이 규정에서 사용하는 용어의 뜻은 다음과 같다.")]
    rows = "| 직급 | 금액 |\n| --- | --- |\n| 1급 | 80,000원 |\n| 2급 | 70,000원 |\n| 3급 | 60,000원 |"
    if broken:
        rows = "| 직급 금액 |\n| --- |\n| 1급 80 000원 |\n| 2급 70,000원 |"
    blocks += [("table", rows), ("text", "제3조(지급) 여비는 출장 종료 후 14일 이내에 지급한다."),
               ("text", "제4조(정산) 다음 쪽 내용")]
    return PE.build_doc(blocks)


def test_align_finds_page_span_and_trims_out_of_page_rows():
    d = _doc()
    span = PE.align(PE.squash(PE.plain(GOLD)), d)
    assert span is not None
    text, tables = PE.span_content(d, *span)
    assert text.startswith("제2조(정의) 이 규정") and text.rstrip().endswith("지급한다.")
    assert "제4조" not in text and "제1조" not in text
    s = PE.score_page("k", "hwp", GOLD, text, tables)
    assert s.num_found == s.num_total  # 80,000 70,000 14 2 3 2 ... 전부 구간 안


def test_broken_table_lowers_teds_and_numbers():
    good = PE.score_page_from_doc("k", "hwp", GOLD, _doc())
    bad = PE.score_page_from_doc("k", "hwp", GOLD, _doc(broken=True))
    assert bad.teds[0] < good.teds[0]
    assert bad.num_found < good.num_found


def test_alignment_failure_scores_zero():
    d = PE.build_doc([("text", "전혀 관계없는 다른 문서의 본문이다. 여비와 무관한 내용만 있다.")])
    s = PE.score_page_from_doc("k", "hwpx", GOLD, d)
    assert not s.aligned and s.text_similarity == 0 and s.teds == [0.0] and s.num_found == 0


def test_nfkc_unifies_compat_brackets():
    a = PE.score_page("k", "hwp", "｢공무원 여비규정｣ 제3조", "「공무원 여비규정」 제3조", [])
    assert a.text_similarity == 1.0


def test_aggregate_is_per_format_and_requires_all_three():
    p1 = PE.PageScore("a", "pdf", True, 0.99, [0.9], 50, 50)
    p2 = PE.PageScore("b", "hwp", True, 0.99, [0.5], 50, 50)
    agg = PE.aggregate([p1, p2])
    assert agg["pdf"]["passed"] and not agg["hwp"]["passed"]
    assert agg["hwp"]["pass"] == {"text_similarity": True, "teds": False, "numeric_recall": True}
    assert PE.THRESHOLDS == {"text_similarity": 0.95, "teds": 0.85, "numeric_recall": 0.98}


def test_empty_rows_are_rows_not_separators():
    from ragkit import quality
    assert quality.parse_markdown_table("| a | b |\n| --- | --- |\n|  |  |\n| 1 | 2 |") == [["a", "b"], ["", ""], ["1", "2"]]
    gold = "서식 제목\n\n| 성명 | 관계 |\n| --- | --- |\n|  |  |\n|  |  |\n\n서식 끝"
    full = PE.score_page_from_doc("k", "hwp", gold, PE.build_doc([("text", "서식 제목"), ("table", "| 성명 | 관계 |\n| --- | --- |\n|  |  |\n|  |  |"), ("text", "서식 끝")]))
    short = PE.score_page_from_doc("k", "hwp", gold, PE.build_doc([("text", "서식 제목"), ("table", "| 성명 | 관계 |\n| --- | --- |\n|  |  |"), ("text", "서식 끝")]))
    assert full.teds == [1.0] and short.teds[0] < 1.0


def test_repeated_sentence_does_not_cut_span_early():
    body = "주) 규격이 20,000~500,000인 난방기로서 해당 적용규격이 없는 경우에는 보간법으로 산출"
    gold = "가스용 표 시작 부분 문장입니다 열이 여러개\n\n" + body + "\n\n" + "중간 내용 " * 20 + "\n\n" + body.replace("20,000", "17,000")
    d = PE.build_doc([("text", p) for p in gold.split("\n\n")] + [("text", "다음 쪽")])
    s = PE.score_page_from_doc("k", "pdf", gold, d)
    assert s.text_similarity > 0.999 and s.num_found == s.num_total


def test_parser_comparison_table_marks_unavailable_without_scores():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("cp", Path(__file__).parents[1] / "scripts/compare_parsers.py")
    cp = importlib.util.module_from_spec(spec); spec.loader.exec_module(cp)
    agg = {"docs": 2, "failed_docs": 0, "text_similarity": 0.9, "teds": None, "numeric_recall": 1.0, "align_failed": 0, "passed": False,
           "sec_per_doc_median": 0.1}
    md = cp.to_md({"rows": [{"parser": "a", "format": "pdf", "unavailable": None, "by_gold": {"gold-v2": agg}},
                            {"parser": "lo", "format": "hwp", "unavailable": "없음", "by_gold": {}}]})
    lines = md.splitlines()
    assert lines[2].startswith("| HWP | lo |") and "미측정" in lines[2] and "0.000" not in lines[2]
    assert "| PDF | a | gold-v2 | 2(0) | 0.900 | - | 1.000 | 0 | 미달 | 0.1 |" == lines[3]
