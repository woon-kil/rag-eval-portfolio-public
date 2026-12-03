from pathlib import Path

import pytest

from ragkit.config import check_pinned_models, deep_merge, index_hash, load_config, run_hash

ROOT = Path(__file__).resolve().parents[1]


def test_extends_merges_onto_base():
    cfg = load_config(ROOT / "configs/exp_00_smoke.yaml")
    assert cfg["retrieval"]["backend"] == "inmemory"
    assert cfg["retrieval"]["top_k"] == 10            # base 값 유지
    assert cfg["embedding"]["model"] == "BAAI/bge-m3"


def test_index_hash_ignores_retrieval_and_generation():
    base = load_config(ROOT / "configs/base.yaml")
    changed = deep_merge(base, {"retrieval": {"rrf_k": 10}, "generation": {"model": "gemma4:26b"}})
    assert index_hash(base) == index_hash(changed)
    assert run_hash(base) != run_hash(changed)


def test_index_hash_changes_with_chunking():
    base = load_config(ROOT / "configs/base.yaml")
    changed = deep_merge(base, {"chunking": {"strategy": "structure"}})
    assert index_hash(base) != index_hash(changed)


def test_hash_is_key_order_independent(tmp_path):
    (tmp_path / "c.txt").write_text("d1\n", encoding="utf-8")
    a = {"parser": {"x": 1, "y": 2}, "chunking": {}, "embedding": {}, "corpus": {"docs": "c.txt"}}
    b = {"corpus": {"docs": "c.txt"}, "embedding": {}, "chunking": {}, "parser": {"y": 2, "x": 1}}
    assert index_hash(a, root=tmp_path) == index_hash(b, root=tmp_path)


def test_run_hash_ignores_name_and_notes():
    base = load_config(ROOT / "configs/base.yaml")
    assert run_hash(base) == run_hash({**base, "name": "x", "notes": "y"})


def test_index_hash_requires_sections():
    with pytest.raises(KeyError):
        index_hash({"parser": {}})


def test_pinning_warnings():
    base = load_config(ROOT / "configs/base.yaml")
    assert check_pinned_models(base) == []             # base는 실제 digest로 고정돼 있어야 함
    unpinned = deep_merge(base, {"generation": {"digest": ""}})
    assert any("digest" in w for w in check_pinned_models(unpinned))
    pinned = deep_merge(base, {"generation": {"digest": "sha256:abc"}})
    assert check_pinned_models(pinned) == []
    bad = deep_merge(pinned, {"generation": {"options": {"num_ctx": 4096}}, "judge": {"family": "qwen"}})
    msgs = check_pinned_models(bad)
    assert any("num_ctx" in m for m in msgs) and any("같은 계열" in m for m in msgs)


def test_hashes_change_when_result_code_changes(monkeypatch):
    # 검증 V3에서 발견: 파서 코드를 바꿔도 index_hash가 같았음
    import ragkit.config as C
    cfg = load_config(Path(__file__).resolve().parents[1] / "configs" / "base.yaml")
    before = (index_hash(cfg), run_hash(cfg))
    monkeypatch.setattr(C, "code_fingerprint", lambda scope="index": "changed-" + scope)
    after = (index_hash(cfg), run_hash(cfg))
    assert before[0] != after[0] and before[1] != after[1]


def test_progress_modules_do_not_affect_run_hash():
    import ragkit.config as C
    files = {f.name for f in C._PKG.rglob("*.py")}
    assert {"plan.py", "verify.py"} <= files and not ({"plan.py", "verify.py"} - C._NON_RESULT_MODULES)
