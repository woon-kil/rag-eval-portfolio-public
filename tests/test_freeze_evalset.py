import collections
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("fe", Path(__file__).parents[1] / "scripts/freeze_evalset.py")
fe = importlib.util.module_from_spec(spec); spec.loader.exec_module(fe)


def _rows():
    rows = [{"q_id": f"h{i:03d}", "doc_id": f"d{i % 5}", "qtype": "fact", "source": "human", "split": "dev"} for i in range(10)]
    for i in range(120):
        t = ["fact", "table", "fact", "unanswerable"][i % 4]
        rows.append({"q_id": f"s{i:03d}", "doc_id": None if t == "unanswerable" else f"d{i % 60}", "qtype": t, "source": "synthetic", "split": "dev"})
    return rows


def test_split_rules():
    a, b = fe.split(_rows()), fe.split(_rows())
    assert [r["split"] for r in a] == [r["split"] for r in b]
    assert all(r["split"] == "dev" for r in a if r["q_id"].startswith("h"))
    sides = collections.defaultdict(set)
    for r in a:
        if r["doc_id"]:
            sides[r["doc_id"]].add(r["split"])
    assert all(len(v) == 1 for v in sides.values())
    assert all(sides[f"d{i}"] == {"dev"} for i in range(5))          # human_v0 문서는 dev
    n_test = sum(r["split"] == "test" for r in a)
    assert abs(n_test - round(fe.TEST_RATIO * len(a))) <= 6
