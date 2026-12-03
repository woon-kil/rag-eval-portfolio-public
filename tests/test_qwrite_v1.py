import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location("v1", Path(__file__).parents[1] / "scripts/qwrite_v1.py")
v1 = importlib.util.module_from_spec(spec); spec.loader.exec_module(v1)

TEXTS = {"old": "제5조 출장비는 1일 2만원으로 한다.", "new": "| 1급 | 30,000 |\n제9조 보고서는 귀국일부터 30일 이내에 낸다."}


def _rows(n_new=2, unans=1, extra=None):
    r = [{"q_id": "h001", "card": "c-h001", "question": "출장 가면 하루에 얼마 받나요", "doc_id": "old", "evidence": "제5조 출장비는 1일 2만원으로 한다.",
          "answer": "2만원", "qtype": "fact", "split": "dev", "source": "human"}]
    for k in range(n_new):
        r.append({"q_id": f"h1{k}", "card": "n01", "question": f"해외 다녀오고 언제까지 서류 제출? {k}", "doc_id": "new",
                  "evidence": "제9조 보고서는 귀국일부터 30일 이내에 낸다.", "answer": "30일", "qtype": "fact", "split": "dev", "source": "human"})
    for k in range(unans):
        r.append({"q_id": f"h2{k}", "card": None, "question": f"없는 제도 {k}", "doc_id": None, "evidence": None, "answer": "문서에 없음",
                  "qtype": "unanswerable", "split": "dev", "source": "human"})
    return r + (extra or [])


def _check(tmp_path, rows, **kw):
    p = tmp_path / "q.jsonl"
    p.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows), encoding="utf-8")
    saved = dict(v1.TARGET)
    v1.TARGET.update({"total": len(rows), "unans_lo": 1, "unans_hi": 2})
    try:
        return v1.check(p, texts=TEXTS, synth_ev=kw.get("se", set()), cand_ids={"c-h001"}, new_docs={"new"})
    finally:
        v1.TARGET.clear(); v1.TARGET.update(saved)


def test_ok(tmp_path):
    assert _check(tmp_path, _rows()) == []


def test_detects_missing_candidate_synth_dup_and_bad_evidence(tmp_path):
    rows = _rows()
    rows[0]["card"] = None
    p = _check(tmp_path, rows)
    assert any("후보 카드 빠짐" in x for x in p)
    p = _check(tmp_path, _rows(), se={v1.qw.squash("제9조 보고서는 귀국일부터 30일 이내에 낸다.")})
    assert sum("합성 질문과 같은 근거" in x for x in p) == 2
    rows = _rows(); rows[1]["evidence"] = "제9조 보고서는 귀국일부터 20일 이내에 낸다."
    assert any("글자 그대로 없음" in x for x in _check(tmp_path, rows))
    rows = _rows(); rows[3]["evidence"] = "x"
    assert any("무답은 문서·근거를 비워야" in x for x in _check(tmp_path, rows))
