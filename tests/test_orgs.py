"""기관 인식·기관 필터(E5)."""
from ragkit.metrics import RetrievedChunk
from ragkit.orgs import OrgFilterRetriever, OrgRecognizer
from ragkit.retrieval import InMemoryLexicalRetriever

CH = [RetrievedChunk("a1", "A", "여비 숙박비 상한", 0), RetrievedChunk("b1", "B", "여비 숙박비 상한", 0),
      RetrievedChunk("c1", "C", "여비 숙박비 상한", 0)]
ORG = {"A": "가나공단", "B": "가나공단본부", "C": "다라㈜"}


def test_recognizer_longest_and_normalized():
    r = OrgRecognizer(ORG.values())
    assert r("가나공단본부 여비는?") == "가나공단본부"          # 더 긴 이름 우선
    assert r("가나 공단 여비는?") == "가나공단"                 # 띄어쓰기 무시
    assert r("다라(주) 여비") == "다라㈜" and r("다라 주식회사") == "다라㈜"
    assert r("모르는기관 여비") is None


def test_filter_keeps_only_recognized_org_and_merges_exclude():
    f = OrgFilterRetriever(InMemoryLexicalRetriever(CH), ORG)
    assert {c.doc_id for c in f.search("가나공단 숙박비 상한", 5)} == {"A"}
    assert f.last_org["가나공단 숙박비 상한"] == "가나공단"
    assert f.search("가나공단 숙박비 상한", 5, ("A",)) == []          # 참조 대상 없음 제외와 합쳐짐
    assert len(f.search("숙박비 상한", 5)) == 3                        # 기관을 못 찾으면 거르지 않음
