from ragkit import requests as R


def req(n, status="진행 중", kind="워크플로우", **kw):
    d = {"id": f"R-{n:03d}", "date": "2026-11-26", "kind": kind, "text": "t", "interpretation": "i", "status": status}
    d.update(kw)
    return d


def test_request_validation():
    assert R.problems([req(1)]) == []
    assert any("outputs" in p for p in R.problems([req(1, "완료", verification=["V1"])]))
    assert any("verification" in p for p in R.problems([req(1, "완료", outputs=["a"])]))
    assert R.problems([req(1, "완료", kind="질문")]) == []                  # 답변만 한 질문
    assert any("note" in p for p in R.problems([req(1, "보류")]))
    assert any("중복" in p for p in R.problems([req(1), req(1)]))


def test_unlinked_unit_commits():
    reqs = [req(1, commits=["abc1234"]), req(2, commits=["not-a-sha"])]
    assert R.unlinked(["abc1234deadbeef", "fff0000aaaa"], reqs) == ["fff0000aaaa"]
    assert R.next_id(reqs) == "R-003"


def test_committed_register_is_valid_and_rendered():
    reqs = R.load()
    assert reqs and R.problems(reqs) == []
    assert R.MD.read_text(encoding="utf-8") == R.render_markdown(reqs)
