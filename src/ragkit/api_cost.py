"""유료 API 비용 추정·상한(R-050 규칙).

- 제출 전 '최악 비용'을 계산한다: 입력 토큰은 UTF-8 바이트 수를 상한으로 쓴다(바이트 단위 BPE는 바이트당
  토큰 1개를 넘지 않으므로 어떤 토크나이저에서도 넘지 않는 상한). 출력은 요청마다 max_output_tokens를 다 쓴다고 본다.
- 승인한 상한(사람 승인, 요청 대장 번호와 함께)에서 이미 쓴 금액을 빼고, 남은 금액보다 최악 비용이 크면 멈춘다.
- 실제 사용량(usage)으로 계산한 비용을 지출 대장(plan/evidence/api_spend.jsonl)에 남긴다.
"""
from __future__ import annotations

import json
from pathlib import Path

# 1M 토큰당 USD. 출처와 확인일을 함께 적는다(바뀌면 새 줄로).
PRICES = {
    "gpt-6.1-sol": {"standard": (2.00, 10.00), "batch": (1.00, 5.00),
                    "source": "OpenAI API pricing(economize.cloud·developersdigest 인용 developers.openai.com), 2026-11-26 확인"},
}


class BudgetExceeded(RuntimeError):
    pass


def usd(model: str, mode: str, input_tokens: int, output_tokens: int) -> float:
    pin, pout = PRICES[model][mode]
    return input_tokens / 1e6 * pin + output_tokens / 1e6 * pout


def worst_case_usd(model: str, mode: str, request_texts: list[str], max_output_tokens: int) -> dict:
    tin = sum(len(t.encode("utf-8")) for t in request_texts)
    tout = max_output_tokens * len(request_texts)
    return {"requests": len(request_texts), "input_tokens_upper": tin, "output_tokens_upper": tout,
            "usd_upper": round(usd(model, mode, tin, tout), 4)}


def spent(ledger: Path, approval: str) -> float:
    if not ledger.exists():
        return 0.0
    return round(sum(r["usd_actual"] for r in map(json.loads, ledger.read_text(encoding="utf-8").splitlines())
                     if r.get("approval") == approval), 6)


def check_budget(worst: float, cap: float, ledger: Path, approval: str) -> float:
    """남은 예산을 돌려준다. 최악 비용이 남은 예산을 넘으면 BudgetExceeded."""
    left = round(cap - spent(ledger, approval), 6)
    if worst > left:
        raise BudgetExceeded(f"최악 비용 ${worst:.4f}이 남은 예산 ${left:.4f}(상한 ${cap}, 승인 {approval})을 넘음")
    return left


def record(ledger: Path, entry: dict) -> None:
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
