import hashlib
import json

import pytest

from ragkit.runner import EvalsetLockError, check_evalset_lock


def test_lock_ok_missing_and_mismatch(tmp_path):
    ev = tmp_path / "set.jsonl"
    ev.write_text('{"q_id": "a"}\n', encoding="utf-8")
    check_evalset_lock(ev)                               # 잠금 없으면 통과(작업용 셋)
    lock = tmp_path / "set.lock.json"
    lock.write_text(json.dumps({"sha256": hashlib.sha256(ev.read_bytes()).hexdigest()}), encoding="utf-8")
    check_evalset_lock(ev)
    ev.write_text('{"q_id": "b"}\n', encoding="utf-8")
    with pytest.raises(EvalsetLockError):
        check_evalset_lock(ev)


def test_repo_frozen_sets_match_locks():
    from pathlib import Path
    root = Path(__file__).parents[1] / "data" / "evalset"
    for name in ("human_v0.jsonl", "evalset_v1.jsonl"):
        if not (root / name).exists():   # 공개본만 있는 clone: make evalset-v1로 복원한 뒤 확인(I-073)
            pytest.skip(f"{name} 없음 — 원문을 가린 공개본만 있음(make evalset-v1로 복원)")
        check_evalset_lock(root / name)


def test_v1_public_files_restore_exactly():
    # 원문을 가린 v1 공개본을 v1 색인으로 되살리면 원래 잠금 해시와 같아야 한다(색인이 있을 때만)
    import importlib.util
    from pathlib import Path
    root = Path(__file__).parents[1]
    spec = importlib.util.spec_from_file_location("ev1pub", root / "scripts" / "evalset_v1_public.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    if not (m.INDEX / "chunks.jsonl").exists():
        pytest.skip("v1 색인(bcd0c8bef0a3) 없음")
    from ragkit.gold_validity import index_lines
    from ragkit.redact import whole_texts
    import json
    W = whole_texts(index_lines(m.INDEX))
    lock = json.loads(m.PUB_LOCK.read_text(encoding="utf-8"))
    for name, meta in lock["sets"].items():
        assert m.do_restore(name, W, write=False) == meta["sha256"]
