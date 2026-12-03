import json

import pytest

from ragkit import api_cost
from ragkit import judge as J


def test_worst_case_uses_utf8_bytes_and_max_output():
    w = api_cost.worst_case_usd("gpt-6.1-sol", "batch", ["가나다", "ab"], 1000)   # 9 + 2 바이트
    assert w["input_tokens_upper"] == 11 and w["output_tokens_upper"] == 2000
    assert w["usd_upper"] == round(11 / 1e6 * 1.0 + 2000 / 1e6 * 5.0, 4)


def test_budget_guard_counts_spent_per_approval(tmp_path):
    led = tmp_path / "spend.jsonl"
    api_cost.record(led, {"approval": "R-051", "usd_actual": 2.5})
    api_cost.record(led, {"approval": "R-999", "usd_actual": 100})
    assert api_cost.check_budget(0.4, 3.0, led, "R-051") == 0.5
    with pytest.raises(api_cost.BudgetExceeded):
        api_cost.check_budget(0.6, 3.0, led, "R-051")


def test_request_body_hides_model_and_is_strict_schema():
    body = J.request_body(J.user_text("질문", "참고", None, "[1] 문서\n본문", "답"))
    s = json.dumps(body, ensure_ascii=False)
    assert "qwen" not in s and "exaone" not in s and "없음(무답 질문)" in s
    assert body["text"]["format"]["strict"] is True and body["max_output_tokens"] == J.MAX_OUTPUT_TOKENS


def test_parse_output_accepts_valid_and_rejects_truncated():
    ok = {"status": "completed", "usage": {"input_tokens": 10, "output_tokens": 5},
          "output": [{"type": "reasoning"}, {"type": "message", "content": [{"type": "output_text",
                     "text": json.dumps({"correctness": "partial", "grounded": True, "reason": "일부"})}]}]}
    g, u = J.parse_output(ok)
    assert g["correctness"] == "partial" and u["output_tokens"] == 5
    assert J.parse_output({"status": "incomplete", "output": []})[0] is None
    bad = dict(ok, output=[{"type": "message", "content": [{"type": "output_text", "text": '{"correctness": "maybe"}'}]}])
    assert J.parse_output(bad)[0] is None
