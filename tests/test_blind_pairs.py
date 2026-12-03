import importlib.util
import json
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("bp", Path(__file__).parents[1] / "scripts/blind_pairs.py")
bp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bp)


def test_score_maps_left_right_to_models(tmp_path, monkeypatch):
    monkeypatch.setattr(bp, "OUT", tmp_path)
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "key.json").write_text(json.dumps({"runs": [{"model": "A"}, {"model": "B"}], "pairs": {
        "p01": {"q_id": "h1", "left": "A", "right": "B"}, "p02": {"q_id": "h2", "left": "B", "right": "A"},
        "p03": {"q_id": "h3", "left": "A", "right": "B"}, "p04": {"q_id": "h4", "left": "B", "right": "A"}}}))
    ch = tmp_path / "c.json"
    ch.write_text(json.dumps({"tag": "t", "choices": {"p01": {"choice": "right"}, "p02": {"choice": "right"}, "p03": {"choice": "tie"}}}))
    r = bp.score("t", ch)
    assert r["wins"] == {"A": 1, "B": 1} and r["ties"] == 1 and r["missing"] == ["p04"]
    ch.write_text(json.dumps({"tag": "other", "choices": {}}))
    with pytest.raises(SystemExit):
        bp.score("t", ch)
