from ragkit.failcls import classify, item_meta, version_map

ORG = {"a1": "A공단", "a2": "A공단", "src": "A공단", "b1": "B공사", "a1old": "A공단"}


def row(rank, top5):
    return {"rank": rank, "top5_doc_ids": top5}


def test_ok_when_gold_first():
    assert classify(row(1, ["a1"]), {"doc_id": "a1", "qtype": "fact"}, ORG) == "OK"


def test_rank_push_same_and_other_regulation():
    it = {"doc_id": "a1", "qtype": "fact"}
    assert classify(row(2, ["a1", "a1"]), it, ORG) == "P1"
    assert classify(row(3, ["a2", "a1"]), it, ORG) == "P2"
    assert classify(row(None, ["a2"]), it, ORG) == "M1"


def test_other_org_beats_rank_push_and_miss():
    it = {"doc_id": "a1", "qtype": "fact"}
    assert classify(row(2, ["b1", "a1"]), it, ORG) == "O1"
    assert classify(row(None, ["b1"]), it, ORG) == "O1"


def test_delegation_unresolved_only_for_twohop_with_source_first():
    two = {"doc_id": "a1", "qtype": "twohop", "meta": "{'src_doc': 'src', 'tgt_title': 'x'}"}
    assert item_meta(two)["src_doc"] == "src"
    assert classify(row(None, ["src", "a2"]), two, ORG) == "D1"
    assert classify(row(2, ["a2", "a1"]), two, ORG) == "P2"
    assert classify(row(2, ["src", "a1"]), {"doc_id": "a1", "qtype": "fact"}, ORG) == "P2"


def test_old_version_in_top5_is_v1(tmp_path):
    p = tmp_path / "vt.csv"
    p.write_text("rule_key,title,version_seq,kind,effective_from,effective_to,is_current,corpus_doc_ids\n"
                 "r1,t,1,제정,2020-01-01,2024-01-01,False,a1old\nr1,t,2,개정,2024-01-01,,True,a1\n", encoding="utf-8")
    v = version_map(p)
    assert v["a1old"] == ("r1", False)
    assert classify(row(2, ["a1old", "a1"]), {"doc_id": "a1", "qtype": "revision"}, ORG, v) == "V1"
    assert classify(row(2, ["a2", "a1"]), {"doc_id": "a1", "qtype": "revision"}, ORG, v) == "P2"
