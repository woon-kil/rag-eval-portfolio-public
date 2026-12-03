"""평가셋 v2 검색 평가: 잠금 파일 위치 지정, 종류별·묶음 부트스트랩 요약."""
import json

import pytest

from ragkit.metrics import group_bootstrap_ci
from ragkit.runner import EvalsetLockError, check_evalset_lock, summarize


def test_group_bootstrap_matches_mean_and_is_wider_with_correlated_groups():
    scores = [1, 1, 1, 1, 0, 0, 0, 0]
    one = group_bootstrap_ci(scores, ["a", "a", "a", "a", "b", "b", "b", "b"])
    many = group_bootstrap_ci(scores, list("abcdefgh"))
    assert one.mean == many.mean == 0.5
    assert (one.high - one.low) > (many.high - many.low)        # 묶음 2개면 구간이 훨씬 넓다


def test_summary_splits_kinds_and_sources():
    recs = [{"qtype": "twohop", "source": "human", "group": "g1", "hit@5": 1, "rr@10": 1, "ndcg@10": 1},
            {"qtype": "twohop", "source": "claude_draft", "group": "g2", "hit@5": 0, "rr@10": 0, "ndcg@10": 0},
            {"qtype": "fact", "source": "synthetic", "group": "g3", "hit@5": 1, "rr@10": 1, "ndcg@10": 1}]
    s = summarize(recs)
    assert s["hit@5_twohop"]["n"] == 2 and s["hit@5_twohop"]["mean"] == 0.5
    assert s["hit@5_twohop"]["by_source_claude_draft"]["mean"] == 0
    assert s["hit@5_onehop"]["n"] == 1 and "hit@5_revision" not in s


def test_lock_elsewhere(tmp_path):
    ev = tmp_path / "e.jsonl"
    ev.write_text("x\n", encoding="utf-8")
    lock = tmp_path / "other.lock.json"
    lock.write_text(json.dumps({"sha256": "0" * 64}), encoding="utf-8")
    with pytest.raises(EvalsetLockError):
        check_evalset_lock(ev, lock)


def test_holdout_only_in_p8_and_once_per_config(tmp_path):
    from ragkit.plan import PlanError, require_holdout
    with pytest.raises(PlanError):
        require_holdout("E5", tmp_path, {"current_phase": "P7"})
    require_holdout("E5", tmp_path, {"current_phase": "P8"})              # 처음은 허용
    d = tmp_path / "abc_holdout"
    d.mkdir()
    (d / "summary.json").write_text(json.dumps({"name": "E5"}), encoding="utf-8")
    with pytest.raises(PlanError):
        require_holdout("E5", tmp_path, {"current_phase": "P8"})          # 같은 설정 두 번째는 거부
    require_holdout("E4'", tmp_path, {"current_phase": "P8"})            # 다른 설정은 허용
