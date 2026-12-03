import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location("qwrite", Path(__file__).parents[1] / "scripts/qwrite.py")
qw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qw)

TEXT = {"d1": "제5조(숙박비) 광역시 출장 시 1박 숙박비는 80,000원을 한도로 실비 지급한다.\n\n| 구분 | 금액 |\n| --- | --- |\n| 1급 | 35,000원 |"}


def _items(n=50, table=13, unans=5):
    out = []
    for i in range(n):
        if i < unans:
            out.append(dict(q_id=f"h{i:03d}", question=f"없는 내용 {i}?", doc_id=None, evidence=None, answer="문서에 없음",
                            qtype="unanswerable", split="dev", source="human"))
        elif i < unans + table:
            out.append(dict(q_id=f"h{i:03d}", question=f"일급 직원 하루 얼마 받지 {i}?", doc_id="d1", evidence="| 1급 | 35,000원 |",
                            answer="35,000원", qtype="table", split="dev", source="human"))
        else:
            out.append(dict(q_id=f"h{i:03d}", question=f"부산 가면 하룻밤 잘 때 상한이 {i}?", doc_id="d1",
                            evidence="광역시 출장 시 1박 숙박비는 80,000원을 한도로", answer="8만 원", qtype="fact", split="dev", source="human"))
    return out


def _write(tmp_path, items):
    p = tmp_path / "q.jsonl"
    p.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in items) + "\n", encoding="utf-8")
    return p


def test_valid_set_passes(tmp_path):
    assert qw.check(_write(tmp_path, _items()), TEXT) == []


def test_counts_evidence_and_overlap_are_checked(tmp_path):
    items = _items(n=49, table=12, unans=8)
    items[20]["evidence"] = "광역시 출장 시 1박 숙박비는 90,000원"          # 원문에 없는 근거
    items[21]["question"] = "광역시 출장 시 1박 숙박비는 80,000원 한도?"      # 근거 단어 그대로
    p = qw.check(_write(tmp_path, items), TEXT)
    assert any("문항 수 49" in x for x in p) and any("표 질문 12" in x for x in p) and any("무답 8" in x for x in p)
    assert any("h020" in x and "글자 그대로" in x for x in p) and any("h021" in x and "겹침" in x for x in p)


def test_freeze_refuses_failed_check_and_overwrite(tmp_path, monkeypatch):
    monkeypatch.setattr(qw, "ROOT", tmp_path)
    (tmp_path / "data/evalset").mkdir(parents=True)
    monkeypatch.setattr(qw, "check", lambda src: ["문항 수 49 (목표 50)"])
    import pytest
    with pytest.raises(SystemExit, match="검사 실패"):
        qw.freeze(_write(tmp_path, _items(n=49)))
    (tmp_path / "data/evalset/human_v0.jsonl").write_text("x")
    with pytest.raises(SystemExit, match="이미 동결"):
        qw.freeze(_write(tmp_path, _items()))


DOC = {"doc_id": "d1", "org": "기관", "title": "여비규정", "md": "제1조(목적) 목적을 정한다.\n제5조(숙박비) 광역시 출장 시 1박 숙박비는 80,000원을 한도로 실비 지급한다.\n제6조 끝.\n\n| 구분 | 금액 | 비고 |\n| --- | --- | --- |\n| 1급 일비 | 35,000원 | 1일당 |\n| 2급 일비 | 30,000원 | 1일당 |\n| 개정 2023. 7. 1. | 1 | x |"}


def test_pool_is_deterministic_and_filters_revision_rows():
    p1, p2 = qw.pool_for(DOC), qw.pool_for(dict(DOC))
    assert p1 == p2
    kinds = [k for k, _, _ in p1]
    assert kinds.count("f") == 1 and kinds.count("t") == 2
    assert not any("개정" in ev for _, _, ev in p1)


def test_cards_carry_evidence_answer_and_context():
    pool = qw.make_pool([DOC])
    tj = next(j for j, it in enumerate(pool["d1"]["items"]) if it[0] == "t")
    cards = qw.cards_from([DOC], pool, {"_meta": {}, "0.0": "8만 원 한도", f"0.{tj}": "표 답"})
    f, t = cards
    assert f["qtype"] == "fact" and f["answer"] == "8만 원 한도" and f["context"] == [l for l in DOC["md"].split("\n") if l.strip()][0:4]  # 근거 앞 2줄(있는 만큼)·뒤 2줄
    assert t["qtype"] == "table" and t["context"][0].startswith("| 구분") and t["context"][1] == t["evidence"]


def test_assemble_picks_edits_renumbers_and_appends_unanswerable(tmp_path, monkeypatch):
    monkeypatch.setattr(qw, "WORK", tmp_path)
    rows = _items(n=6, table=2, unans=1)            # h000 무답, h001~h002 표, h003~h005 사실
    rows[3]["question"] = "극속가봉 질문 3?"
    dl = _write(tmp_path, rows)
    sel = tmp_path / "sel.json"
    sel.write_text(json.dumps({"v0": ["h003", "h001"], "v1": ["h002", "h004", "h005"], "edits": {"h003": ["극속", "근속"]}}, ensure_ascii=False))
    out = qw.assemble(dl, sel)
    got = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]
    assert [g["q_id"] for g in got] == ["h001", "h002", "h003"]
    assert got[0]["question"] == "근속가봉 질문 3?" and got[2]["qtype"] == "unanswerable"
    assert len((tmp_path / "questions_v1_candidates.jsonl").read_text(encoding="utf-8").splitlines()) == 3
    sel.write_text(json.dumps({"v0": ["h001"], "v1": [], "edits": {"h001": ["없는글자", "x"]}}))
    import pytest
    with pytest.raises(SystemExit, match="고칠 글자"):
        qw.assemble(dl, sel)


def test_assemble_converts_unanswerable_that_had_an_answer(tmp_path, monkeypatch):
    monkeypatch.setattr(qw, "WORK", tmp_path)
    rows = _items(n=3, table=1, unans=2)            # h000·h001 무답, h002 표
    dl = _write(tmp_path, rows)
    sel = tmp_path / "sel.json"
    sel.write_text(json.dumps({"v0": ["h002"], "v1": [], "convert": {"h001": {"qtype": "table", "doc_id": "d1",
                   "evidence": "| 1급 | 35,000원 |", "answer": "35,000원"}}}, ensure_ascii=False))
    got = [json.loads(x) for x in qw.assemble(dl, sel).read_text(encoding="utf-8").splitlines()]
    assert [g["qtype"] for g in got] == ["table", "unanswerable", "table"]
    assert got[2]["question"] == rows[1]["question"] and got[2]["evidence"] == "| 1급 | 35,000원 |"
