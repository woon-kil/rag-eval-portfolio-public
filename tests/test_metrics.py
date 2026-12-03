import pytest

from ragkit.metrics import (
    RetrievedChunk,
    bootstrap_ci,
    first_hit_rank,
    is_hit,
    ndcg_at_k,
    paired_bootstrap_ci,
    reciprocal_rank_at_k,
)

EVID = "07:30부터 10:30 사이에서 30분 단위로 출근 시각을 선택할 수 있다"


def chunk(cid, doc, text):
    return RetrievedChunk(cid, doc, text)


def test_hit_requires_same_doc():
    assert not is_hit(chunk("c", "other", EVID), "duty", EVID)


def test_hit_ignores_whitespace_differences():
    # 파서마다 줄바꿈 위치가 달라도 같은 근거로 판정해야 한다
    reflowed = "직원은 07:30부터\n10:30 사이에서  30분 단위로 출근\n시각을 선택할 수 있다. 다음 문장."
    assert is_hit(chunk("c", "duty", reflowed), "duty", EVID)


def test_same_doc_wrong_chunk_is_not_hit():
    # 문서 단위 판정이었다면 정답으로 셌을 과대평가 사례
    assert not is_hit(chunk("c", "duty", "제12조(연가의 사용) 연가는 반일 단위로 사용할 수 있다."), "duty", EVID)


def test_evidence_cut_at_chunk_boundary_still_hits():
    # 근거 대부분이 청크에 들어 있고 끝 몇 글자만 다음 청크로 넘어간 경우
    cut = "직원은 07:30부터 10:30 사이에서 30분 단위로 출근 시각을 선택할 수"
    assert is_hit(chunk("c", "duty", cut), "duty", EVID, threshold=85)


@pytest.mark.parametrize("fragment", ["30분 단위로", "선택할 수 있다.", "07:30부터 10:30"])
def test_short_fragment_of_evidence_is_not_hit(fragment):
    # 회귀 테스트: 근거 문장의 짧은 조각만 담은 청크가 정답으로 세어지던 버그
    assert not is_hit(chunk("c", "duty", fragment), "duty", EVID)


def test_rank_and_rank_metrics():
    results = [chunk("a", "x", "무관"), chunk("b", "duty", EVID), chunk("c", "duty", EVID)]
    rank = first_hit_rank(results, "duty", EVID)
    assert rank == 2
    assert reciprocal_rank_at_k(rank, 10) == pytest.approx(0.5)
    assert ndcg_at_k(rank, 10) == pytest.approx(1 / 1.584962500721156)
    assert reciprocal_rank_at_k(None, 10) == 0.0
    assert ndcg_at_k(11, 10) == 0.0


def test_paired_bootstrap_detects_clear_improvement():
    a = [0] * 50 + [1] * 50
    b = [1] * 90 + [0] * 10
    ci = paired_bootstrap_ci(a, b, seed=1)
    assert ci.mean == pytest.approx(0.4)
    assert ci.low > 0 and ci.excludes_zero()


def test_paired_bootstrap_no_difference_includes_zero():
    a = [1, 0] * 50
    ci = paired_bootstrap_ci(a, list(a), seed=1)
    assert ci.low <= 0 <= ci.high and not ci.excludes_zero()


def test_paired_bootstrap_is_deterministic_with_seed():
    a, b = [0, 1, 1, 0, 1] * 10, [1, 1, 1, 0, 1] * 10
    assert paired_bootstrap_ci(a, b, seed=7) == paired_bootstrap_ci(a, b, seed=7)


def test_paired_bootstrap_rejects_mismatched_lengths():
    with pytest.raises(ValueError):
        paired_bootstrap_ci([1, 0], [1])


def test_ci_width_shrinks_with_more_questions():
    # 문항 수가 늘면 신뢰구간이 좁아진다 (50문항 vs 150문항)
    small = bootstrap_ci([1, 0] * 25, seed=3)
    large = bootstrap_ci([1, 0] * 75, seed=3)
    assert (large.high - large.low) < (small.high - small.low)


def test_hit_requires_numbers_to_match_exactly():
    from ragkit.metrics import RetrievedChunk, is_hit
    ev = "| 기획담당이사 | 98,765,000 |"
    wrong = RetrievedChunk("c1", "d", "|구분|연봉액| |감사|97,531,000| |기획담당이사|97,531,000| |시설담당이사|97,531,000|")
    right = RetrievedChunk("c2", "d", "|구분|연봉액| |이사장|123,456,000| |기획담당이사|98,765,000| |감사|98,765,000|")
    assert not is_hit(wrong, "d", ev)          # I-041: 숫자만 다른 행
    assert is_hit(right, "d", ev)
    # 숫자 없는 근거는 기존처럼 부분 일치 허용(청크 경계에서 앞 글자가 조금 잘린 경우)
    assert is_hit(RetrievedChunk("c3", "d", "출장을 마친 날부터 7일 이내에 증빙서류를 첨부하여 여비를 정산하여야"), "d",
                  "출장을 마친 날부터 7일 이내에 증빙서류를 첨부하여 여비를 정산하여야 한다")


def test_number_cut_at_chunk_edge_is_not_a_mismatch():
    from ragkit.metrics import RetrievedChunk, is_hit
    ev = "6월의 기간을 시보로 임용하고, 근무성적이 양호한 경우에 정규직원으로 임용한다. <개정 2014.4.14.>"
    cut = RetrievedChunk("c1", "d", "앞 내용. 6월의 기간을 시보로 임용하고, 근무성적이 양호한 경우에 정규직원으로 임용한다. <개정 2014.4.1")
    assert is_hit(cut, "d", ev)                 # 청크 끝에서 잘린 개정일(h022)
    mid = RetrievedChunk("c2", "d", "6월의 기간을 시보로 임용하고, 근무성적이 양호한 경우에 정규직원으로 임용한다. <개정 2014.4.1> 다음 조문")
    assert not is_hit(mid, "d", ev)             # 청크 중간에서 숫자가 다르면 불일치


def test_v4_boundary_fragment():
    ev = "⑤ 시설관리담당자는 점검 결과표를 작성·보관하고 점검에 따른 기록을 정리 3년간 유지 관리토록 하여야 한다."
    head = RetrievedChunk("c1", "d", "기록을 정리 3년간 유지 관리토록 하여야 한다.\n\n제49조(결과분석) ① 부서의 장은 점검 결과를 분석한다.")
    assert not is_hit(head, "d", ev)                                   # v3: 덮은 비율 부족
    assert is_hit(head, "d", ev, answer="3년간 유지 관리해야 합니다.")    # v4: 뒷조각 + 답의 숫자
    assert not is_hit(head, "d", ev, answer="5년간 보관합니다.")         # 답의 숫자가 조각에 없음
    tail = RetrievedChunk("c2", "d", "제47조(보고) 내용 생략.\n⑤ 시설관리담당자는 점검 결과표를 작성·보관하고")
    assert not is_hit(tail, "d", ev, answer="3년간")                     # 앞조각에 답 숫자 없음
    short = RetrievedChunk("c3", "d", "하여야 한다.\n제50조 다른 내용")
    assert not is_hit(short, "d", ev, answer="문서 내용")                 # 15글자 미만 조각
    assert not is_hit(head, "other", ev, answer="3년간")                  # 다른 문서
