"""정답 유효성 점검: 근거 문장이 사라지면 '만료'."""
from ragkit.evalset import EvalItem
from ragkit.gold_validity import DocText, check, summary

DOCS = {"A": ["제1조(목적) 가나다", "| 수당 | 월 1,000원 |", "② 보조 문장"], "S": ["가나다는 A규정에 따른다."]}


def items():
    return [
        EvalItem("q1", "?", "A", "|수당|월 1,000원|", "월 1,000원", "table", "dev", "human"),
        EvalItem("q2", "?", "A", "제1조(목적) 가나다", "가나다", "twohop", "dev", "human",
                 meta={"aux_evidence": ["② 보조 문장"], "src_doc": "S", "src_line": "가나다는 A규정에 따른다."}),
        EvalItem("q3", "?", None, None, "문서에 없음", "unanswerable", "dev", "human"),
        EvalItem("q4", "?", None, None, "없음", "notarget", "dev", "human", exclude_docs=("A",)),
    ]


def test_all_valid_on_unchanged_docs():
    s = summary(check(items(), DocText(DOCS)))
    assert s["expired"] == [] and s["status"] == {"유효": 2, "점검 대상 아님": 2}


def test_fault_injection_each_kind_is_caught():
    cases = {
        "답 줄이 없음": ({**DOCS, "A": [DOCS["A"][0], DOCS["A"][2]]}, {"q1"}),
        "보조 줄이 없음": ({**DOCS, "A": DOCS["A"][:2]}, {"q2"}),
        "출발 문장이 없음": ({**DOCS, "S": ["다른 문장"]}, {"q2"}),
        "근거 문서가 코퍼스에 없음": ({"S": DOCS["S"]}, {"q1", "q2", "q4"}),
    }
    for why, (docs, expect) in cases.items():
        res = check(items(), DocText(docs))
        assert set(summary(res)["expired"]) == expect, why
        assert any(why in r.get("why", []) for r in res), why
