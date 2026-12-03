import importlib.util
import random
from pathlib import Path

spec = importlib.util.spec_from_file_location("sq", Path(__file__).parents[1] / "scripts/synth_questions.py")
sq = importlib.util.module_from_spec(spec); spec.loader.exec_module(sq)

SEG = "제3조 출장비는 1일 2만원으로 한다.\n| 직급 | 일비 |\n|---|---|\n| 1급 | 30,000 |\n"


def test_check_accepts_verbatim_and_rejects_others():
    ok = {"qtype": "fact", "question": "출장비는?", "answer": "2만원", "evidence": "제3조 출장비는 1일 2만원으로 한다."}
    assert sq.check(ok, SEG, ["table", "fact"]) is None
    assert sq.check({**ok, "evidence": "출장비는 1일 3만원으로 한다."}, SEG, ["fact"]) == "근거가 발췌와 글자 불일치"
    assert sq.check({**ok, "qtype": "unanswerable"}, SEG, ["fact"]) == "요청하지 않은 종류"
    assert sq.check({**ok, "qtype": "table"}, SEG, ["table"]) == "표 질문인데 근거가 표 행 아님"
    assert sq.check({**ok, "qtype": "table", "evidence": "| 1급 | 30,000 |"}, SEG, ["table"]) is None
    assert sq.check({"qtype": "unanswerable", "question": "q", "answer": "문서에 없음", "evidence": "x"}, SEG, ["unanswerable"]) == "무답인데 근거 있음"
    assert sq.check({**ok, "evidence": "문의 [전화번호]"}, "문의 [전화번호]", ["fact"]) == "가려진 값 근거"


def test_excerpt_contains_table_line_and_is_deterministic():
    text = ("가" * 3000 + "\n") * 5 + "| 1급 | 30,000 |\n" + ("나" * 3000 + "\n") * 5
    a = sq.excerpt(text, random.Random("s")); b = sq.excerpt(text, random.Random("s"))
    assert a == b and "| 1급 | 30,000 |" in a[1] and len(a[1]) <= sq.EXCERPT_CHARS
    assert sq.ask(a[1], 7) == ["table", "fact", "unanswerable"] and sq.ask("본문", 1) == ["fact", "fact"]
