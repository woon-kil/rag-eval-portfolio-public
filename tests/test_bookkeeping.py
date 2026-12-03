from ragkit import plan as P


def test_spend_ledger_only_commit_is_not_blocked_by_checkpoint(monkeypatch):
    """I-046: 지출 대장만 바뀐 커밋이 '체크포인트 없음'으로 막히면 체크포인트(깨끗한 트리 필요)와 교착."""
    from ragkit import checkpoint as CP
    monkeypatch.setattr(P, "_staged_files", lambda: {"plan/evidence/api_spend.jsonl"})
    monkeypatch.setattr(CP, "commits_since_checkpoint", lambda: ["a", "b"])
    monkeypatch.setattr(CP, "needs_checkpoint", lambda since, pending: True)
    monkeypatch.setattr(P.V, "unverified", lambda *a: [])
    assert P._checkpoint_block(((), [])) is None
    monkeypatch.setattr(P, "_staged_files", lambda: {"plan/evidence/api_spend.jsonl", "src/ragkit/judge.py"})
    assert P._checkpoint_block(((), [])) is not None      # 코드가 섞이면 여전히 막음


def test_fix_record_commit_is_not_blocked_by_checkpoint(monkeypatch):
    """I-058: 새 '수정 후 통과' 검증 기록을 함께 올리는 결함 수정 커밋은 체크포인트 요구에서 예외."""
    from ragkit import checkpoint as CP
    monkeypatch.setattr(P, "_staged_files", lambda: {"tests/test_plan.py", "plan/verifications.jsonl"})
    monkeypatch.setattr(CP, "commits_since_checkpoint", lambda: ["a", "b"])
    monkeypatch.setattr(CP, "needs_checkpoint", lambda since, pending: True)
    monkeypatch.setattr(P.V, "unverified", lambda *a: [])
    monkeypatch.setattr(P.V, "_known_issue_ids", lambda: {"I-1"})
    old = [{"id": "V1", "verdict": "통과"}]
    chk = [{"what": "w", "method": "결함 주입", "result": "r", "pass": True},
           {"what": "w", "method": "직접 관찰", "result": "r", "pass": True}]
    fix = {"id": "V2", "date": "d", "covers": ["abc1234"], "scope": "s", "checks": chk,
           "verdict": "수정 후 통과", "fixes": "f", "issues": ["I-1"], "verifier": "v"}
    monkeypatch.setattr(P.V, "staged_log", lambda: old + [fix])
    assert P._checkpoint_block(((), old)) is None
    monkeypatch.setattr(P.V, "staged_log", lambda: old)                     # 새 기록 없음
    assert P._checkpoint_block(((), old)) is not None
    monkeypatch.setattr(P.V, "staged_log", lambda: old + [dict(fix, verdict="통과")])   # 수정 아님
    assert P._checkpoint_block(((), old)) is not None
    monkeypatch.setattr(P.V, "staged_log", lambda: old + [dict(fix, issues=["I-9"])])   # 대장에 없는 이슈
    assert P._checkpoint_block(((), old)) is not None
