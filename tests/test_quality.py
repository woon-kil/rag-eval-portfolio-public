import math

import pytest

from ragkit.parsers import table_to_markdown
from ragkit.quality import (
    agreement,
    cohen_kappa,
    numeric_token_recall,
    numeric_tokens,
    parse_markdown_table,
    teds,
    text_similarity,
)

GOLD = [["구분", "숙박비 상한(1박)", "일비(1일)"],
        ["서울특별시", "100,000원", "25,000원"],
        ["광역시", "80,000원", "25,000원"],
        ["그 밖의 지역", "70,000원", "25,000원"]]


def test_markdown_roundtrip_with_escaped_pipe():
    rows = [["a", "b|c"], ["1", "2"]]
    assert parse_markdown_table(table_to_markdown(rows)) == rows


def test_teds_identical_is_one():
    assert teds(GOLD, GOLD) == pytest.approx(1.0)
    assert teds(table_to_markdown(GOLD), table_to_markdown(GOLD)) == pytest.approx(1.0)


def test_teds_phantom_column_is_partial_not_zero():
    # PyMuPDF가 만들던 빈 가짜 열: 구조 오류지만 내용은 남아 있으므로 0이 아니어야 한다
    phantom = [[r[0], ""] + r[1:] for r in GOLD]
    score = teds(GOLD, phantom)
    assert 0.5 < score < 0.9


def test_teds_garbled_numbers_lower_than_identical_but_high():
    garbled = [[c.replace("80,000원", "80 000 ,원") for c in r] for r in GOLD]
    score = teds(GOLD, garbled)
    assert 0.9 < score < 1.0          # TEDS는 숫자 깨짐에 둔감하다


def test_numeric_recall_catches_what_teds_misses():
    garbled = table_to_markdown([[c.replace("80,000원", "80 000 ,원") for c in r] for r in GOLD])
    gold = table_to_markdown(GOLD)
    # 숫자 토큰 8개(머리글의 (1박)·(1일) 2개 + 행마다 2개 x 3행) 중 80,000 하나가 깨짐
    assert numeric_token_recall(gold, garbled) == pytest.approx(7 / 8)
    # 같은 깨짐에 TEDS는 0.98로 높게 나온다: 숫자 기준을 따로 두는 이유
    assert teds(gold, garbled) > 0.95
    assert numeric_token_recall(gold, gold) == 1.0


def test_numeric_tokens_keep_separators():
    toks = numeric_tokens("2026-11-25 07:30 출근, 80,000원, 제5조, 3.5%")
    assert toks == {"2026-11-25": 1, "07:30": 1, "80,000": 1, "5": 1, "3.5": 1}
    assert numeric_token_recall("숫자 없음", "아무거나") is None


def test_text_similarity_ignores_whitespace():
    assert text_similarity("제1조 목적", "제1조\n목적") == 1.0
    assert text_similarity("제1조 목적", "제1조") == pytest.approx(3 / 5)


def test_kappa_catches_base_rate_trap():
    # 답변의 90%가 충실할 때 무조건 '충실'이라고 하는 채점자: 일치율 0.9, κ = 0
    human = [1] * 90 + [0] * 10
    lazy = [1] * 100
    assert agreement(human, lazy) == pytest.approx(0.9)
    assert cohen_kappa(human, lazy) == pytest.approx(0.0)


def test_kappa_perfect_and_known_value():
    a = [1, 1, 0, 0, 1, 0, 1, 0]
    assert cohen_kappa(a, a) == pytest.approx(1.0)
    # 관측 일치 6/8 = 0.75, 우연 일치 0.5 → κ = 0.5
    b = [1, 1, 0, 0, 0, 1, 1, 0]
    assert cohen_kappa(a, b) == pytest.approx(0.5)


def test_kappa_undefined_when_single_label():
    assert math.isnan(cohen_kappa([1, 1, 1], [1, 1, 1]))
    with pytest.raises(ValueError):
        cohen_kappa([1], [1, 0])
