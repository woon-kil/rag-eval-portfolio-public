from ragkit import issues as I
from ragkit import verify as V


def iss(n, status="열림", sev="중간", res=""):
    return {"id": f"I-{n:03d}", "date": "2026-11-26", "phase": "P1", "title": "t", "kind": "결함",
            "severity": sev, "status": status, "symptom": "s", "resolution": res}


def test_issue_validation():
    assert I.problems([iss(1)]) == []
    assert any("resolution" in p for p in I.problems([iss(1, status="해결")]))      # 해결엔 처리 내용 필요
    assert any("중복" in p for p in I.problems([iss(1), iss(1)]))
    assert any("severity" in p for p in I.problems([iss(1, sev="치명")]))


def test_blocking_and_next_id():
    assert [i["id"] for i in I.blocking([iss(1, sev="높음"), iss(2), iss(3, "보류", "높음", "감수")])] == ["I-001"]
    assert I.next_id([iss(1), iss(7)]) == "I-008" and I.next_id([]) == "I-001"


def _rec(verdict, issues=None, fixes="f"):
    r = {"id": "V9", "date": "d", "covers": ["abc1234"], "scope": "s", "verdict": verdict, "verifier": "x",
         "fixes": fixes, "checks": [{"what": "a", "method": "결함 주입", "result": "r", "pass": verdict != "실패"},
                                     {"what": "b", "method": "다른 환경 재현", "result": "r", "pass": True}]}
    if issues is not None:
        r["issues"] = issues
    return r


def test_defect_found_in_verification_must_be_documented():
    assert any("issues" in p for p in V.record_problems(_rec("수정 후 통과")))          # 이슈 없이 결함 수정 → 거부
    assert V.record_problems(_rec("수정 후 통과", ["I-001"]), {"I-001"}) == []
    assert any("없는 ID" in p for p in V.record_problems(_rec("수정 후 통과", ["I-099"]), {"I-001"}))
    assert V.record_problems(_rec("통과", fixes=""), {"I-001"}) == []                    # 결함 없으면 이슈 불필요
    assert "abc1234" not in V.covered([_rec("수정 후 통과")], set())


def test_committed_issue_register_is_valid_and_rendered():
    issues = I.load()
    assert issues and I.problems(issues) == []
    assert I.ISSUES_MD.read_text(encoding="utf-8") == I.render_markdown(issues)
