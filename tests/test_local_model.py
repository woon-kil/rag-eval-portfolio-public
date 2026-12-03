"""I-060: 캐시의 스냅샷을 huggingface_hub 버전과 무관하게 찾는다."""
import pytest

from ragkit.indexer import local_model


def _cache(tmp_path, rev="abc123", main=True, config=True):
    repo = tmp_path / "models--BAAI--bge-m3"
    snap = repo / "snapshots" / rev
    snap.mkdir(parents=True)
    if config:
        (snap / "config.json").write_text("{}")
    (snap / "pytorch_model.bin").write_text("w")       # onnx/·imgs/는 없음(불완전 스냅샷)
    if main:
        (repo / "refs").mkdir()
        (repo / "refs" / "main").write_text(rev + "\n")
    return snap


def test_incomplete_snapshot_found_via_refs_main(tmp_path, monkeypatch):
    snap = _cache(tmp_path)
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    assert local_model("BAAI/bge-m3") == (str(snap), "abc123")


def test_pinned_revision_without_refs_main(tmp_path, monkeypatch):
    snap = _cache(tmp_path, rev="953dc6f6", main=False)
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    assert local_model("BAAI/bge-m3", "953dc6f6") == (str(snap), "953dc6f6")
    with pytest.raises(RuntimeError):
        local_model("BAAI/bge-m3")                         # 고정 없음 + refs/main 없음


def test_missing_model_or_config_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    with pytest.raises(RuntimeError):
        local_model("BAAI/none")
    _cache(tmp_path, config=False)
    with pytest.raises(RuntimeError):
        local_model("BAAI/bge-m3")


def test_cache_dir_rules(tmp_path, monkeypatch):
    from ragkit.indexer import hf_cache_dir
    for k in ("HF_HUB_CACHE", "HF_HOME", "XDG_CACHE_HOME"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert hf_cache_dir() == tmp_path / ".cache" / "huggingface" / "hub"
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    assert hf_cache_dir() == tmp_path / "hf" / "hub"
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "c"))
    assert hf_cache_dir() == tmp_path / "c"


def test_download_skips_network_when_cached(tmp_path, monkeypatch):
    import sys, types
    from ragkit.indexer import download_model
    _cache(tmp_path)
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path))
    calls = []
    fake = types.SimpleNamespace(snapshot_download=lambda *a, **k: calls.append(a) or str(tmp_path / "x" / "new1"))
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake)
    assert download_model("BAAI/bge-m3") == "abc123" and calls == []        # 캐시에 있음 → 네트워크 없음
    assert download_model("BAAI/other") == "new1" and len(calls) == 1      # 없을 때만 받음
