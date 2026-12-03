from ragkit import checkpoint as CP


def test_checkpoint_needed_only_after_cycle_completes():
    assert CP.needs_checkpoint(["a", "b"], pending=[]) is True          # 단위 작업+검증 끝, 체크포인트 없음
    assert CP.needs_checkpoint(["a"], pending=[("a", "[P1] feat")]) is False   # 아직 검증 전
    assert CP.needs_checkpoint([], pending=[]) is False                 # 직전 체크포인트가 HEAD


def test_doc_edit_must_not_run_ahead_of_synced_rev():
    st = {"source_doc": {"synced_rev": 87}}
    assert CP.doc_edit_problem(st, []) is None
    assert CP.doc_edit_problem(st, [{"rev": 87}]) is None
    assert "synced_rev" in CP.doc_edit_problem(st, [{"rev": 87}, {"rev": 88}])
