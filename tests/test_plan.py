import copy
from pathlib import Path

import pytest

from ragkit.plan import PLAN_MD_PATH, PlanError, check, load_state, render_markdown, require_test_split, status_text
from ragkit.runner import run

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def live():
    """커밋된 실제 기준 상태. 정합성·PLAN.md 동기화처럼 '지금 상태'를 검사할 때만 쓴다."""
    return load_state()


@pytest.fixture
def state(live):
    """P0 진입 직후로 고정한 상태. 진행(게이트 통과)에 따라 테스트가 깨지지 않게 한다."""
    s = copy.deepcopy(live)
    s["current_phase"] = "P0"
    s["gates"] = [g for g in s["gates"] if g["phase"] == "P0"]
    s["test_split"]["allowed"] = False
    return s


def test_committed_state_is_consistent(live):
    assert check(live) == []


def test_plan_md_is_generated_from_state(live):
    # plan/PLAN.md를 손으로 고치거나 state.json만 바꾸고 다시 생성하지 않으면 실패한다
    assert PLAN_MD_PATH.read_text(encoding="utf-8") == render_markdown(live)


def test_status_names_phase_gate_and_deliverables(live):
    text = status_text(live)
    cur = live["current_phase"]
    assert f"현재 Phase: {cur}" in text
    assert "진입 근거:" in text and "없음" not in text.split("진입 근거:")[1].split("\n")[0]
    assert "다음 게이트" in text


def test_phase_without_entry_gate_is_rejected(state):
    s = copy.deepcopy(state)
    s["current_phase"] = "P1"            # P1 진입 게이트 기록 없이 P1로 넘어간 경우
    assert any("진입 게이트" in p for p in check(s))


def test_later_gate_passed_but_phase_not_advanced(state):
    s = copy.deepcopy(state)
    s["gates"].append({"gate": "P1 진입", "phase": "P1", "date": "2026-12-01", "verdict": "통과",
                       "decider": "사용자", "evidence": ["P0 성공 기준 충족"]})
    assert any("current_phase" in p for p in check(s))


def test_gate_record_needs_decider_and_evidence(state):
    s = copy.deepcopy(state)
    s["gates"][0]["decider"] = ""
    assert any("decider" in p for p in check(s))


def test_floor_must_be_below_min(state):
    s = copy.deepcopy(state)
    s["criteria"]["P1"]["teds_floor"] = 0.9
    assert any("teds_floor" in p for p in check(s))


def test_test_split_blocked_until_allowed(state, tmp_path, monkeypatch):
    with pytest.raises(PlanError):
        require_test_split(state)
    # I-059: 러너 차단을 실제 상태 파일이 아니라 허가 전 상태(fixture)로 확인한다.
    # 실제 test 허가(P4) 뒤에도 이 테스트가 깨지지 않게 한다.
    import ragkit.runner as R
    monkeypatch.setattr(R, "require_test_split", lambda: require_test_split(state))
    with pytest.raises(PlanError):
        run(ROOT / "configs/exp_00_smoke.yaml", "test", tmp_path)
    s = copy.deepcopy(state)
    s["test_split"]["allowed"] = True
    assert any("P4 이전" in p for p in check(s))      # P4 전에 허가하면 정합성 위반


# --- 사람 개입을 한 번의 답으로 줄이는 명령 (review / decide / allow-test) ---
from ragkit.plan import allow_test, decide, evidence_rows, review_text  # noqa: E402


def _full_evidence(state):
    return {"collected_at": "2026-11-28", "items": [
        {"criterion": c, "measured": "측정값", "met": True, "source": "data/raw/manifest.csv"}
        for c in [p for p in state["phases"] if p["id"] == state["current_phase"]][0]["success"]]}


def test_review_asks_one_question(state):
    text = review_text(state, None, pending=[], blockers=[])
    assert "증거 없음" in text and "권고: 보류" in text
    assert text.strip().splitlines()[-1].startswith("질문: P1 진입을 통과/보류/실패")
    assert "권고: 통과" in review_text(state, _full_evidence(state), pending=[], blockers=[])
    held = review_text(state, _full_evidence(state), pending=[("abcdef1234", "[P0] feat: x")], blockers=[])
    assert "미검증 단위 작업: abcdef1" in held and "권고: 통과" not in held
    blocked = review_text(state, _full_evidence(state), pending=[],
                          blockers=[{"id": "I-006", "title": "표 탐지"}])
    assert "열린 높음 이슈: I-006" in blocked and "권고: 통과" not in blocked


def test_decide_pass_advances_phase_and_stays_consistent(state):
    new = decide(state, "통과", '사용자("통과", 2026-11-28 10:00)', _full_evidence(state), today="2026-11-28")
    assert new["current_phase"] == "P1" and state["current_phase"] == "P0"   # 원본 불변
    assert new["gates"][-1]["gate"] == "P1 진입" and check(new) == []


def test_decide_pass_with_unmet_needs_reason(state):
    with pytest.raises(PlanError):
        decide(state, "통과", "사용자", None)
    new = decide(state, "통과", "사용자", None, reason="표 문서는 P1 초반에 보충")
    assert new["current_phase"] == "P1" and "예외 사유" in new["gates"][-1]["open"][0]


def test_decide_hold_keeps_phase(state):
    new = decide(state, "보류", "사용자", None, reason="HWP 9건뿐")
    assert new["current_phase"] == "P0" and check(new) == []
    with pytest.raises(PlanError):
        decide(state, "통과", "  ", _full_evidence(state))       # 결정자 없음


def test_allow_test_only_in_p4(state):
    with pytest.raises(PlanError):
        allow_test(state, "사용자")
    s = copy.deepcopy(state)
    for ph in ("P1", "P2", "P3", "P4"):
        s = decide(s, "통과", "사용자", _full_evidence(s))
    assert check(allow_test(s, "사용자")) == []


def test_evidence_matches_success_criteria_by_text(state):
    ev = _full_evidence(state)
    ev["items"][0]["criterion"] = "오타가 난 기준"
    rows = evidence_rows(state, ev)
    assert rows[0]["met"] is None and all(r["met"] for r in rows[1:])


def test_status_on_last_phase_still_names_gate(state):
    # 마지막 Phase에서도 '다음 게이트' 안내가 빠지지 않아야 한다(I-057)
    s = copy.deepcopy(state)
    last = list(s["phases"])[-1] if isinstance(s["phases"], dict) else s["phases"][-1]["id"]
    s["current_phase"] = last
    assert "다음 게이트: 없음(마지막 Phase)" in status_text(s)


def _v1_closed(live):
    """v1 종료(P4 '프로젝트 종료' 통과) 직후 상태. 실제 진행(P5 이후)에 따라 테스트가 깨지지 않게 고정한다."""
    from ragkit.plan import CLOSING_GATE
    s = copy.deepcopy(live)
    order = ["P0", "P1", "P2", "P3", "P4"]
    s["gates"] = [g for g in s["gates"] if g["phase"] in order]
    s["current_phase"] = "P4"
    s["test_split"].update({"allowed": True, "approved_by": "사용자(v1 승인)", "approved_at": "2026-11-28"})
    s["test_split"].pop("history", None)
    assert any(g["gate"] == CLOSING_GATE for g in s["gates"])
    return s


def _advance(s, upto):
    while s["current_phase"] != upto:
        s = decide(s, "통과", "사람(테스트)", _full_evidence(s), today="2026-12-01")
    return s


def test_reopen_after_close_records_reopens_and_revokes_test(live):
    # v1 종료 뒤 P5 진입은 '재개'로 기록되고, v1의 test 허가는 v2로 넘어가지 않는다(R-108)
    s = _v1_closed(live)
    assert check(s) == []
    new = decide(s, "통과", '사용자("통과")', _full_evidence(s), today="2026-12-01")
    g = new["gates"][-1]
    assert g["gate"] == "P5 진입" and g["reopens"].startswith("프로젝트 종료 (P4")
    assert new["current_phase"] == "P5" and check(new) == []
    ts = new["test_split"]
    assert ts["allowed"] is False and ts["history"][-1]["approved_by"] == "사용자(v1 승인)"
    assert s["test_split"]["allowed"] is True                       # 원본 불변
    # 결함 주입: reopens를 지우면 정합성 검사가 잡는다
    bad = copy.deepcopy(new)
    bad["gates"][-1].pop("reopens")
    assert any("재개 기록" in p for p in check(bad))


def test_test_split_only_in_version_final_phase(live):
    s = _advance(_v1_closed(live), "P6")
    with pytest.raises(PlanError):
        allow_test(s, "사용자")                                      # v2 중간(P6)에는 허가 불가
    bad = copy.deepcopy(s)
    bad["test_split"]["allowed"] = True
    assert any("v2 진행 중" in p for p in check(bad))
    s8 = _advance(s, "P8")
    assert check(allow_test(s8, "사용자")) == []
    s10 = _advance(s, "P10")
    bad = copy.deepcopy(s10)
    bad["test_split"]["allowed"] = True
    assert any("v3 진행 중" in p for p in check(bad))
    assert check(allow_test(_advance(s10, "P12"), "사용자")) == []


def test_final_gate_records_project_close(live):
    # 마지막 Phase(P12)의 종료 판정을 기록할 수 있어야 한다(I-064). 앞 버전 종료(P4)는 P12 종료로 세지 않는다.
    from ragkit.plan import CLOSING_GATE, closing_gate
    s = _advance(_v1_closed(live), "P12")
    assert s["current_phase"] == "P12" and closing_gate(s) is None
    assert "다음 게이트: 없음(마지막 Phase)" in status_text(s)
    ev = _full_evidence(s)
    held = decide(s, "보류", "사람(테스트)", ev, reason="더 볼 것", today="2026-12-20")
    assert closing_gate(held) is None and held["gates"][-1]["gate"] == CLOSING_GATE
    done = decide(s, "통과", "사람(테스트)", ev, today="2026-12-20")
    g = done["gates"][-1]
    assert g["gate"] == CLOSING_GATE and g["phase"] == "P12" and done["current_phase"] == "P12"
    assert check(done) == []
    assert "프로젝트 종료 판정 통과" in status_text(done)
    with pytest.raises(PlanError):
        decide(done, "통과", "사람(테스트)", ev, today="2026-12-20")


def test_p8_close_then_p9_reopens(live):
    # v2 종료(P8 '프로젝트 종료') 뒤 P9 진입은 재개로 기록된다(v3, R-170)
    from ragkit.plan import CLOSING_GATE
    s = _advance(_v1_closed(live), "P8")
    s["gates"].append({"gate": CLOSING_GATE, "phase": "P8", "date": "2026-12-03", "verdict": "통과",
                       "decider": "사람(테스트)", "evidence": ["P8 기준 충족"]})   # v2 종료 기록(실제 상태와 같은 모양)
    assert check(s) == []
    s9 = decide(s, "통과", "사람(테스트)", _full_evidence(s), today="2026-12-04")
    g = s9["gates"][-1]
    assert s9["current_phase"] == "P9" and g["gate"] == "P9 진입" and g["reopens"].startswith("프로젝트 종료 (P8")
    assert s9["test_split"]["allowed"] is False and check(s9) == []


def test_leaving_version_end_revokes_test(live):
    # 버전 마지막 Phase(P8)에서 허가된 test가 다음 버전(P9)으로 넘어가지 않는다
    s8 = allow_test(_advance(_v1_closed(live), "P8"), "사용자(승인)", today="2026-12-03")
    s9 = decide(s8, "통과", "사람(테스트)", _full_evidence(s8), today="2026-12-03")
    assert s9["current_phase"] == "P9" and s9["test_split"]["allowed"] is False
    assert s9["test_split"]["history"][-1]["revoked_by"].startswith("다음 버전 진입")
    assert check(s9) == []


def test_revoke_test_moves_approval_to_history(live):
    # test는 1회만: 허가를 끄면 runner가 막고, 승인 기록은 history에 남는다
    from ragkit.plan import require_test_split, revoke_test
    s8 = allow_test(_advance(_v1_closed(live), "P8"), "사용자(승인)", today="2026-12-03")
    off = revoke_test(s8, "사용자(끄기)", today="2026-12-03")
    ts = off["test_split"]
    assert ts["allowed"] is False and ts["approved_by"] == ""
    assert ts["history"][-1] == {"phase": "P8", "approved_by": "사용자(승인)", "approved_at": "2026-12-03",
                                 "revoked_by": "사용자(끄기)", "revoked_at": "2026-12-03"}
    with pytest.raises(PlanError):
        require_test_split(off)
    with pytest.raises(PlanError):
        revoke_test(off, "사용자")                                  # 이미 꺼짐
    assert check(off) == []


def test_closing_gate_revokes_test(live):
    # 프로젝트 종료 '통과'를 기록하면 test 허가가 자동으로 꺼진다. 보류는 그대로 둔다
    from ragkit.plan import require_test_split
    s8 = allow_test(_advance(_v1_closed(live), "P12"), "사용자(승인)", today="2026-12-03")
    ev = _full_evidence(s8)
    held = decide(s8, "보류", "사람(테스트)", ev, reason="더 볼 것", today="2026-12-20")
    assert held["test_split"]["allowed"] is True
    done = decide(s8, "통과", "사람(테스트)", ev, today="2026-12-20")
    assert done["test_split"]["allowed"] is False
    assert done["test_split"]["history"][-1]["revoked_by"].startswith("프로젝트 종료 판정")
    with pytest.raises(PlanError):
        require_test_split(done)
    assert check(done) == []


def test_holdout_allowed_in_p12_once_per_config(tmp_path):   # P-032
    import json as _j
    from ragkit.plan import require_holdout, PlanError
    require_holdout("E5-org-v3", tmp_path, {"current_phase": "P12"})          # 아직 없음 → 허용
    d = tmp_path / "x_holdout"; d.mkdir(); (d / "summary.json").write_text(_j.dumps({"name": "E5-org-v3"}))
    import pytest as _p
    with _p.raises(PlanError):
        require_holdout("E5-org-v3", tmp_path, {"current_phase": "P12"})      # 같은 설정 두 번째 → 거부
    require_holdout("E5-org-v3-fault-cand100", tmp_path, {"current_phase": "P12"})   # 다른 설정 → 허용
    with _p.raises(PlanError):
        require_holdout("E5-org-v3", tmp_path / "none", {"current_phase": "P11"})  # 다른 Phase → 거부
