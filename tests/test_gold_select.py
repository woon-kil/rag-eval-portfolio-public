import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("gold_select", Path(__file__).parents[1] / "scripts/gold_select.py")
gs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gs)


def _rows():
    return [{"doc_id": f"d{i}", "ext": e, "org": f"o{i % 5}", "title": ""}
            for i, e in enumerate(["hwp"] * 6 + ["pdf"] * 6)]


def test_pick_docs_is_deterministic_and_one_doc_per_org():
    a = gs.pick_docs(_rows(), seed=1, n_docs={"hwp": 2, "hwpx": 0, "pdf": 9})
    assert a == gs.pick_docs(_rows(), seed=1, n_docs={"hwp": 2, "hwpx": 0, "pdf": 9})
    orgs = [d["org"] for d in a]
    assert len(orgs) == len(set(orgs)) == 5  # 기관 5개뿐이므로 PDF는 남은 3개 기관만
    assert sum(d["ext"] == "hwp" for d in a) == 2


def test_pick_pages_caps_and_depends_only_on_seed_and_doc():
    assert gs.pick_pages([3, 5, 9, 12], "x", seed=7, k=2) == gs.pick_pages([3, 5, 9, 12], "x", seed=7, k=2)
    assert gs.pick_pages([4], "x", seed=7, k=2) == [4]
    assert gs.pick_pages([1, 2, 3], "x", seed=7, k=0) == []


def test_gold_check_detects_changed_file(tmp_path):
    import hashlib, json, pytest
    spec2 = importlib.util.spec_from_file_location("gold_review", Path(__file__).parents[1] / "scripts/gold_review.py")
    gr = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(gr)
    (tmp_path / "md").mkdir()
    (tmp_path / "md" / "a_p1.md").write_text("| x | y |\n| --- | --- |\n| 1 | 2 |\n", encoding="utf-8")
    h = hashlib.sha256((tmp_path / "md" / "a_p1.md").read_bytes()).hexdigest()
    (tmp_path / "gold.lock.json").write_text(json.dumps({"version": "t", "files_sha256": {"a_p1": h}}), encoding="utf-8")
    assert gr.check(tmp_path)
    (tmp_path / "md" / "a_p1.md").write_text("| x | y |\n| --- | --- |\n| 1 | 3 |\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        gr.check(tmp_path)


def test_gold_check_v2_lock_with_per_page_paths(tmp_path):
    import hashlib, json, pytest
    spec2 = importlib.util.spec_from_file_location("gold_review", Path(__file__).parents[1] / "scripts/gold_review.py")
    gr = importlib.util.module_from_spec(spec2)
    spec2.loader.exec_module(gr)
    for d, k, body in (("md", "a_p1", "| x |\n| --- |\n| 1 |\n"), ("md_v2", "b_p2", "문단\n")):
        (tmp_path / d).mkdir()
        (tmp_path / d / f"{k}.md").write_text(body, encoding="utf-8")
    h = lambda p: hashlib.sha256((tmp_path / p).read_bytes()).hexdigest()
    lock = {"version": "gold-v2", "files": {"a_p1": {"path": "md/a_p1.md", "sha256": h("md/a_p1.md")},
                                            "b_p2": {"path": "md_v2/b_p2.md", "sha256": h("md_v2/b_p2.md")}}}
    (tmp_path / "gold-v2.lock.json").write_text(json.dumps(lock), encoding="utf-8")
    assert gr.check(tmp_path, "gold-v2")
    (tmp_path / "md_v2" / "b_p2.md").write_text("바뀐 문단\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        gr.check(tmp_path, "gold-v2")
