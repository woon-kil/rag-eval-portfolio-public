import collections
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("ss", Path(__file__).parents[1] / "scripts/synth_select.py")
ss = importlib.util.module_from_spec(spec); spec.loader.exec_module(ss)


def _cands():
    out = []
    for i in range(300):
        t = ["table", "fact", "fact", "unanswerable"][i % 4] if i < 120 else ["table", "fact"][i % 2]
        out.append({"cand_id": f"c{i}", "doc_id": f"d{i % 150}", "qtype": t, "question": f"질문 {i} 출장비",
                    "evidence": "" if t == "unanswerable" else f"출장비 {i}", "answer": "a", "reject": None})
    out.append({"cand_id": "bad", "doc_id": "d0", "qtype": "table", "question": "q", "evidence": "x", "answer": "a", "reject": "근거가 발췌와 글자 불일치"})
    return out


def test_select_quota_perdoc_deterministic_and_rewrite_share():
    a, b = ss.select(_cands(), "s"), ss.select(_cands(), "s")
    assert [x["cand_id"] for x in a] == [x["cand_id"] for x in b]
    assert collections.Counter(x["qtype"] for x in a) == collections.Counter(ss.QUOTA)
    assert max(collections.Counter(x["doc_id"] for x in a).values()) <= ss.PER_DOC
    assert "bad" not in {x["cand_id"] for x in a}
    rw = [x for x in a if x["rewrite"]]
    assert len(rw) == round(len(a) * ss.RW_SHARE) and all(x["qtype"] != "unanswerable" for x in rw)
    rest = [x["overlap"] for x in a if not x["rewrite"] and x["overlap"] is not None]
    assert min(x["overlap"] for x in rw) >= max(rest)


def test_overlap():
    assert ss.overlap("출장비 얼마", "출장비 얼마") == 1.0 and ss.overlap("가나", "다라") == 0.0


def test_per_doc_cap(monkeypatch):
    monkeypatch.setattr(ss, "QUOTA", {"unanswerable": 0, "table": 0, "fact": 10})
    c = [{"cand_id": f"c{i}", "doc_id": f"d{i % 5}", "qtype": "fact", "question": "q", "evidence": "e", "answer": "a", "reject": None}
         for i in range(30)]
    s = ss.select(c, "s")
    assert len(s) == 10 and max(collections.Counter(x["doc_id"] for x in s).values()) == 2
