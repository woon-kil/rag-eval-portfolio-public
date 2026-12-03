import json
from pathlib import Path

import pytest

from ragkit.evalset import EvalSetError, composition_report, lexical_overlap, load_evalset, rewrite_candidates

ROOT = Path(__file__).resolve().parents[1]


def write(tmp_path, rows):
    p = tmp_path / "ev.jsonl"
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    return p


def row(**kw):
    base = {"q_id": "q1", "question": "질문", "doc_id": "d1", "evidence": "근거", "answer": "답",
            "qtype": "fact", "split": "dev", "source": "human"}
    base.update(kw)
    return base


def test_sample_evalset_loads_and_splits():
    all_items = load_evalset(ROOT / "data/evalset/sample.jsonl")
    dev = load_evalset(ROOT / "data/evalset/sample.jsonl", split="dev")
    assert len(all_items) == 6 and len(dev) == 4


def test_answerable_needs_evidence(tmp_path):
    with pytest.raises(EvalSetError):
        load_evalset(write(tmp_path, [row(evidence=None)]))


def test_unanswerable_must_not_have_evidence(tmp_path):
    with pytest.raises(EvalSetError):
        load_evalset(write(tmp_path, [row(qtype="unanswerable")]))


def test_duplicate_qid_rejected(tmp_path):
    with pytest.raises(EvalSetError):
        load_evalset(write(tmp_path, [row(), row()]))


def test_bad_enum_rejected(tmp_path):
    with pytest.raises(EvalSetError):
        load_evalset(write(tmp_path, [row(split="train")]))


def test_lexical_overlap_flags_copied_questions():
    ev = "연가는 반일 단위로 사용할 수 있으며 사용 3일 전까지 승인을 받아야 한다"
    copied = "연가는 반일 단위로 사용할 수 있으며?"
    natural = "오전만 쉬고 싶은데 휴가를 반나절로 쓸 수 있어?"
    assert lexical_overlap(copied, ev) > lexical_overlap(natural, ev)


def test_rewrite_candidates_only_synthetic(tmp_path):
    items = load_evalset(ROOT / "data/evalset/sample.jsonl")
    cands = rewrite_candidates(items, top_ratio=0.5)
    synth = {i.q_id for i in items if i.source == "synthetic"}
    assert cands and all(q in synth for q, _ in cands)


def test_composition_report():
    rep = composition_report(load_evalset(ROOT / "data/evalset/sample.jsonl"))
    assert rep["total"] == 6
    assert rep["table_ratio"] == pytest.approx(1 / 6, abs=1e-3)
    assert rep["unanswerable_ratio"] == pytest.approx(1 / 6, abs=1e-3)
