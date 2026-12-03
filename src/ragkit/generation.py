"""검색 결과로 답을 만드는 생성 단계(Ollama). 생성 모델 선정(R-052)과 이후 실험이 같이 쓴다.

- 프롬프트는 이 파일의 상수로 고정하고 해시를 결과에 남긴다(결과를 본 뒤 바꾸면 해시가 달라진다).
- 문맥은 검색 순위대로 넣되 generation.context_token_budget을 넘지 않게 자른다. 토크나이저가 모델마다
  달라 글자 수로 근사한다(CHARS_PER_TOKEN). 실제 입력 토큰은 Ollama의 prompt_eval_count로 기록한다.
- 모델은 태그로 부르되, 실행 전에 설치본 digest가 설정의 generation.digest와 같은지 확인한다.
"""
from __future__ import annotations

import hashlib
import json
import urllib.request
from dataclasses import dataclass

from .metrics import RetrievedChunk

NOT_IN_DOCS = "문서에 없음"
CHARS_PER_TOKEN = 1.5   # 한국어 규정 문서 근사(문맥 예산 자르기용). 실제 토큰은 prompt_eval_count로 기록

SYSTEM_PROMPT = (
    "당신은 공공기관 내부 규정 문서에 대한 질문에 답하는 도우미입니다.\n"
    "규칙:\n"
    "1. 아래 [문서 발췌]에 있는 내용만 근거로 답합니다. 일반 상식이나 다른 기관의 규정으로 추측하지 않습니다.\n"
    f"2. 발췌에 답이 없으면 다른 말 없이 정확히 '{NOT_IN_DOCS}'이라고만 답합니다.\n"
    "3. 질문이 특정 기관을 말하면 그 기관 문서의 내용으로만 답합니다.\n"
    "4. 금액·기간·비율 같은 숫자는 발췌에 적힌 그대로 씁니다.\n"
    "5. 한두 문장으로 간결하게 답하고, 근거로 쓴 발췌 번호를 [1]처럼 문장 끝에 붙입니다."
)
USER_TEMPLATE = "[문서 발췌]\n{context}\n\n[질문]\n{question}"


def prompt_hash() -> str:
    return hashlib.sha256((SYSTEM_PROMPT + "\x00" + USER_TEMPLATE).encode("utf-8")).hexdigest()[:12]


def build_context(chunks: list[RetrievedChunk], titles: dict[str, str], budget_tokens: int) -> tuple[str, list[str]]:
    """검색 순위대로 '[n] 기관 문서명\\n본문'을 붙이되 예산(글자 근사)을 넘는 청크부터는 넣지 않는다.
    첫 청크는 예산을 넘어도 넣는다(빈 문맥 방지). 반환: 문맥 문자열, 넣은 chunk_id 목록."""
    budget_chars = int(budget_tokens * CHARS_PER_TOKEN)
    parts, used, total = [], [], 0
    for c in chunks:
        block = f"[{len(parts) + 1}] {titles.get(c.doc_id, c.doc_id)}\n{c.text.strip()}"
        if parts and total + len(block) > budget_chars:
            break
        parts.append(block)
        used.append(c.chunk_id)
        total += len(block)
    return "\n\n".join(parts), used


@dataclass
class Generated:
    answer: str
    prompt_eval_count: int
    eval_count: int
    total_ms: float
    load_ms: float
    prompt_ms: float
    eval_ms: float


class OllamaGenerator:
    def __init__(self, gen_cfg: dict, host: str = "http://127.0.0.1:11434"):
        self.cfg, self.host = gen_cfg, host
        self.model = gen_cfg["model"]

    def _post(self, path: str, body: dict, timeout: float = 600) -> dict:
        req = urllib.request.Request(self.host + path, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())

    def installed_digest(self) -> str | None:
        with urllib.request.urlopen(self.host + "/api/tags", timeout=30) as r:
            tags = json.loads(r.read())["models"]
        return next((("sha256:" + m["digest"]) for m in tags if m["name"] == self.model), None)

    def check_digest(self) -> None:
        got, want = self.installed_digest(), self.cfg.get("digest")
        if got != want:
            raise RuntimeError(f"{self.model} digest 불일치: 설치 {got} / 설정 {want}")

    def generate(self, question: str, context: str, keep_alive: str = "10m") -> Generated:
        body = {"model": self.model, "stream": False, "think": bool(self.cfg.get("think", False)),
                "keep_alive": keep_alive, "options": self.cfg.get("options", {}),
                "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                             {"role": "user", "content": USER_TEMPLATE.format(context=context, question=question)}]}
        r = self._post("/api/chat", body)
        ns = 1e6
        return Generated(answer=r["message"]["content"].strip(), prompt_eval_count=r.get("prompt_eval_count", 0),
                         eval_count=r.get("eval_count", 0), total_ms=r.get("total_duration", 0) / ns,
                         load_ms=r.get("load_duration", 0) / ns, prompt_ms=r.get("prompt_eval_duration", 0) / ns,
                         eval_ms=r.get("eval_duration", 0) / ns)

    def unload(self) -> None:
        """GPU에서 내린다(AGENTS: 테스트 뒤 keep_alive 0)."""
        self._post("/api/generate", {"model": self.model, "keep_alive": 0}, timeout=120)
