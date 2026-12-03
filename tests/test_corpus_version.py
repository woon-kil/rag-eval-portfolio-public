import pytest

from ragkit import config as C


def _cfg(tmp_path, ids):
    (tmp_path / "c.txt").write_text("# 주석\n" + "\n".join(ids) + "\n\n", encoding="utf-8")
    return {"parser": {"chain": ["a"]}, "chunking": {"size_chars": 500}, "embedding": {"model": "m"}, "corpus": {"docs": "c.txt"}}


def test_index_hash_depends_on_corpus_content_not_path_or_order(tmp_path):
    a = C.index_hash(_cfg(tmp_path, ["d2", "d1"]), root=tmp_path)
    b = C.index_hash(_cfg(tmp_path, ["d1", "d2"]), root=tmp_path)              # 순서만 다름
    c = C.index_hash(_cfg(tmp_path, ["d1", "d2", "d3"]), root=tmp_path)        # 문서 추가
    assert a == b and a != c


def test_corpus_required_and_no_duplicates(tmp_path):
    cfg = _cfg(tmp_path, ["d1"])
    del cfg["corpus"]
    with pytest.raises(KeyError):
        C.index_hash(cfg, root=tmp_path)
    with pytest.raises(ValueError):
        C.index_hash(_cfg(tmp_path, ["d1", "d1"]), root=tmp_path)


def test_corpus_rows_refuses_missing_docs(tmp_path, monkeypatch):
    from ragkit import indexer
    man = tmp_path / "m.csv"
    man.write_text("doc_id,org,title,ext,dup_of,exclude\nd1,A,t,hwp,,\nd2,A,t,hwp,d1,\n", encoding="utf-8")
    monkeypatch.setattr(indexer, "corpus_doc_ids", lambda cfg: ["d1"])
    assert [r["doc_id"] for r in indexer.corpus_rows({}, man)] == ["d1"]
    monkeypatch.setattr(indexer, "corpus_doc_ids", lambda cfg: ["d1", "d2"])            # d2는 중복 표시
    with pytest.raises(ValueError):
        indexer.corpus_rows({}, man)


def test_corpus_rows_merges_manifests(tmp_path, monkeypatch):
    # v2: corpus.manifests로 v1·v2 수집 목록을 합친다. doc_id가 겹치면 멈춘다(R-111)
    from ragkit import indexer
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    a.write_text("doc_id,org,title,ext,dup_of,exclude\nd1,A,t,hwp,,\n", encoding="utf-8")
    b.write_text("doc_id,org,title,ext,dup_of,exclude\nd2,B,t,hwp,,\nd3,B,t,hwp,d2,\n", encoding="utf-8")
    monkeypatch.setattr(indexer, "ROOT", tmp_path)
    monkeypatch.setattr(indexer, "corpus_doc_ids", lambda cfg: ["d1", "d2"])
    cfg = {"corpus": {"manifests": ["a.csv", "b.csv"]}}
    assert [r["doc_id"] for r in indexer.corpus_rows(cfg)] == ["d1", "d2"]
    with pytest.raises(ValueError):                       # v1 목록만으로는 d2가 없다
        indexer.corpus_rows({"corpus": {"manifests": ["a.csv"]}})
    b.write_text("doc_id,org,title,ext,dup_of,exclude\nd1,B,t,hwp,,\nd2,B,t,hwp,,\n", encoding="utf-8")
    with pytest.raises(ValueError):                       # 목록끼리 doc_id 겹침
        indexer.corpus_rows(cfg)


def test_corpus_rows_refuses_revision_attachments(tmp_path, monkeypatch):
    """I-077: 신구대조·개정이유 첨부가 코퍼스 목록에 있으면 멈춘다."""
    import pytest
    from ragkit import indexer
    man = tmp_path / "m.csv"
    man.write_text("doc_id,file_name,dup_of,exclude\nd1,규정.hwp,,\nd2,규정(개정 2025.4.1) 개정이유 및 신구대조표.hwp,,\n", encoding="utf-8")
    monkeypatch.setattr(indexer, "corpus_doc_ids", lambda cfg: ["d1"])
    assert [r["doc_id"] for r in indexer.corpus_rows({}, man)] == ["d1"]
    monkeypatch.setattr(indexer, "corpus_doc_ids", lambda cfg: ["d1", "d2"])
    with pytest.raises(ValueError, match="신구대조"):
        indexer.corpus_rows({}, man)


def test_strip_revision_tables_removes_only_old_vs_new_tables():
    from ragkit import indexer
    md = "제1조(목적) 이 규정은 목적을 정한다.\n\n| 현 행 | 개 정(안) |\n| --- | --- |\n| 제2조 90일 | 제2조 120일 |\n\n제3조(기간) 기간은 1년.\n\n| 구분 | 금액 |\n| --- | --- |\n| 일비 | 2만원 |"
    out, n = indexer.strip_revision_tables(md)
    assert n == 1 and "90일" not in out and "120일" not in out
    assert "제1조(목적)" in out and "제3조(기간)" in out and "| 일비 | 2만원 |" in out   # 일반 표·본문은 남김


def test_change_detect_finds_new_top_version_only():
    """변경 감지: 연혁 맨 위 번호가 바뀐 규정만 잡고, 새 판만 골라낸다(결함 주입: 기준보다 새 판 1개 추가)."""
    import importlib.util, pathlib
    p = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "v2_change_detect.py"
    spec = importlib.util.spec_from_file_location("v2_change_detect", p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    base = {"A": {"versions": [{"seq": "2", "text": "규정A [시행 2025. 1. 1.]"}, {"seq": "1", "text": ""}]},
            "B": {"versions": [{"seq": "5", "text": "규정B"}]}}
    cur = {"A": [{"seq": "3", "eff": "2026. 12. 1."}, {"seq": "2"}, {"seq": "1"}], "B": [{"seq": "5"}]}
    out = m.detect(base, cur)
    assert [o["seq"] for o in out] == ["A"] and [v["seq"] for v in out[0]["new_versions"]] == ["3"]
    assert m.detect(base, {"A": [{"seq": "2"}, {"seq": "1"}], "B": [{"seq": "5"}]}) == []
    page = "<a onclick=\"schlPubRulViewHst('N','22','x')\">1. (기관) 규정 [시행 2026. 1. 2.] [기관규정 , 2025. 12. 30., 일부개정]</a>"
    assert m.parse_history(page)[0] == {"seq": "22", "eff": "2026. 1. 2.", "issued": "2025. 12. 30.", "kind": "일부개정",
                                        "text": "1. (기관) 규정 [시행 2026. 1. 2.] [기관규정 , 2025. 12. 30., 일부개정]"}


def test_lenient_hwp_parser_registered_only_by_name():
    """I-070: 관대한 HWP 읽기는 체인 이름으로만 쓰이고, 실제 실패 파일이 있으면 내용을 읽어 낸다."""
    import pathlib, pytest
    from ragkit import indexer
    from ragkit.parsers import build_adapters
    a = build_adapters(["hwp5txt-lenient"])[0]
    assert a.name == "hwp5txt-lenient" and a.extensions == (".hwp",)
    f = pathlib.Path(__file__).resolve().parents[1] / "data/raw/lawgo/files/lawgo-2200000146731-154704961.hwp"
    if not f.exists():
        pytest.skip("원문 없음")
    doc = a.parse(f, "t")
    assert len(doc.blocks) > 10


def test_corpus_rows_refuses_two_main_files_of_one_rule(tmp_path, monkeypatch):
    """I-082: 같은 규정(rule seq)에 본문 파일이 둘이면 멈춘다. 별표·별지·서식 첨부는 허용, 전부·일부개정규정 파일은 거부."""
    from ragkit import indexer
    man = tmp_path / "m.csv"
    man.write_text("doc_id,file_name,dup_of,exclude\n"
                   "lawgo-1-10,보수규정_20250723 개정.hwp,,\n"
                   "lawgo-1-20,보수규정('26.8.27).hwpx,,\n"
                   "lawgo-2-10,직원규정.hwp,,\n"
                   "lawgo-2-11,[별표 제3호]경력 기준표.hwp,,\n"
                   "lawgo-3-10,문서규정 전부개정규정(2023.12.6.).hwp,,\n", encoding="utf-8")
    monkeypatch.setattr(indexer, "corpus_doc_ids", lambda cfg: ["lawgo-1-20", "lawgo-2-10", "lawgo-2-11"])
    assert len(indexer.corpus_rows({}, man)) == 3
    monkeypatch.setattr(indexer, "corpus_doc_ids", lambda cfg: ["lawgo-1-10", "lawgo-1-20"])
    with pytest.raises(ValueError, match="I-082"):
        indexer.corpus_rows({}, man)
    monkeypatch.setattr(indexer, "corpus_doc_ids", lambda cfg: ["lawgo-3-10"])
    with pytest.raises(ValueError, match="I-077"):
        indexer.corpus_rows({}, man)
