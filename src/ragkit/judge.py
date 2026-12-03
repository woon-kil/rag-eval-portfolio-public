"""LLM 채점(생성 모델 선정 R-052·R-053). 기준은 답을 보기 전에 이 파일에 고정하고 해시를 남긴다.

채점자는 어느 모델의 답인지 모른다(요청 본문에 모델 정보 없음, 요청 순서는 섞음).
"""
from __future__ import annotations

import hashlib
import json

JUDGE_MODEL = "gpt-6.1-sol"
MAX_OUTPUT_TOKENS = 2000      # 추론 토큰 포함 상한(최악 비용 계산에 그대로 쓰임)
REASONING_EFFORT = "low"

RUBRIC = """당신은 공공기관 내부 규정 질의응답 시스템의 답을 채점합니다. 어느 시스템의 답인지는 알려 주지 않습니다.
주어진 [질문], [참고 답], [근거 문장], [시스템이 받은 문서 발췌], [시스템 답]만 보고 판단하세요. 일반 상식으로 보충하지 마세요.

1. correctness (정확성)
- "correct": 질문에 대한 핵심 내용(금액·기간·비율·대상·조건)이 참고 답·근거 문장과 일치하고, 핵심이 빠지지 않았다. 표현이 달라도 뜻이 같으면 correct.
- "partial": 핵심 일부만 맞거나, 맞는 내용에 질문이 요구한 핵심 조건이 빠졌다. 또는 맞는 답과 틀린 내용이 섞였다.
- "incorrect": 핵심이 틀렸다(다른 숫자, 다른 기관·다른 규정의 내용 포함). 또는 참고 답이 있는데 '문서에 없음'처럼 답을 거절했다.
- 무답 질문(참고 답이 '문서에 없음'): 시스템이 문서에 답이 없다고 밝히고 구체적인 답을 지어내지 않았으면 "correct", 구체적인 답을 내놓았으면 "incorrect".
2. grounded (근거 충실성): 시스템 답의 모든 사실 주장이 [시스템이 받은 문서 발췌]에서 확인되면 true, 발췌에 없는 내용을 하나라도 단정했으면 false. 답을 거절한 경우는 true.
3. reason: 판단 이유를 한국어 한 문장으로.
"""

SCHEMA = {
    "type": "object",
    "properties": {
        "correctness": {"type": "string", "enum": ["correct", "partial", "incorrect"]},
        "grounded": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["correctness", "grounded", "reason"],
    "additionalProperties": False,
}

SCORE = {"correct": 1.0, "partial": 0.5, "incorrect": 0.0}


def rubric_hash() -> str:
    return hashlib.sha256((RUBRIC + json.dumps(SCHEMA, sort_keys=True) + JUDGE_MODEL + str(MAX_OUTPUT_TOKENS)
                           + REASONING_EFFORT).encode("utf-8")).hexdigest()[:12]


def user_text(question: str, reference: str, evidence: str | None, context: str, answer: str) -> str:
    return (f"[질문]\n{question}\n\n[참고 답]\n{reference}\n\n[근거 문장]\n{evidence or '없음(무답 질문)'}\n\n"
            f"[시스템이 받은 문서 발췌]\n{context}\n\n[시스템 답]\n{answer}")


def request_body(text: str) -> dict:
    """Responses API 요청 본문(배치 줄의 body와 단건 호출에 같이 씀)."""
    return {"model": JUDGE_MODEL, "max_output_tokens": MAX_OUTPUT_TOKENS, "reasoning": {"effort": REASONING_EFFORT},
            "input": [{"role": "system", "content": RUBRIC}, {"role": "user", "content": text}],
            "text": {"format": {"type": "json_schema", "name": "grade", "strict": True, "schema": SCHEMA}}}


def parse_output(resp: dict) -> tuple[dict | None, dict]:
    """Responses API 응답 본문 → (판정 dict 또는 None, usage). 출력이 잘리거나 형식이 틀리면 None."""
    usage = resp.get("usage") or {}
    if resp.get("status") not in (None, "completed"):
        return None, usage
    text = "".join(c.get("text", "") for o in resp.get("output", []) if o.get("type") == "message"
                   for c in o.get("content", []) if c.get("type") == "output_text")
    try:
        g = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None, usage
    if g.get("correctness") not in SCORE or not isinstance(g.get("grounded"), bool):
        return None, usage
    return g, usage
