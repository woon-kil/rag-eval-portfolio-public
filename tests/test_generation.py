import importlib.util
from pathlib import Path

from ragkit.generation import NOT_IN_DOCS, SYSTEM_PROMPT, OllamaGenerator, build_context, prompt_hash
from ragkit.metrics import RetrievedChunk


def test_context_respects_budget_and_order():
    ch = [RetrievedChunk(f"c{i}", "d1", "가" * 300) for i in range(5)]
    ctx, used = build_context(ch, {"d1": "기관 여비규정"}, budget_tokens=500)   # 750자 예산
    assert used == ["c0", "c1"] and ctx.startswith("[1] 기관 여비규정\n") and "[2] 기관 여비규정" in ctx
    ctx1, used1 = build_context(ch[:1], {}, budget_tokens=10)                  # 첫 청크는 예산 넘어도 넣음
    assert used1 == ["c0"]


def test_prompt_is_fixed_and_mentions_refusal():
    assert NOT_IN_DOCS in SYSTEM_PROMPT and len(prompt_hash()) == 12 and prompt_hash() == prompt_hash()


def test_generator_sends_think_options_and_parses(monkeypatch):
    g = OllamaGenerator({"model": "m", "think": False, "options": {"temperature": 0, "seed": 42, "num_ctx": 8192}})
    sent = {}
    def fake(path, body, timeout=600):
        sent.update(body)
        return {"message": {"content": " 8만 원입니다 [1] "}, "prompt_eval_count": 900, "eval_count": 12,
                "total_duration": 2_000_000_000, "load_duration": 0, "prompt_eval_duration": 5e8, "eval_duration": 1.5e9}
    monkeypatch.setattr(g, "_post", fake)
    r = g.generate("질문", "[1] 문서\n본문")
    assert sent["think"] is False and sent["options"]["seed"] == 42 and sent["messages"][0]["content"] == SYSTEM_PROMPT
    assert r.answer == "8만 원입니다 [1]" and r.total_ms == 2000 and r.eval_count == 12


def test_split_keeps_type_quota(tmp_path):
    spec = importlib.util.spec_from_file_location("ga", Path(__file__).parents[1] / "scripts/generate_answers.py")
    ga = importlib.util.module_from_spec(spec); spec.loader.exec_module(ga)
    # 분할 기록에 평가셋 해시를 남기는데, 공개본만 있는 clone에는 원본 평가셋이 없다(I-073): 임시 파일로 대신한다
    ga.ROOT, ga.EVALSET = tmp_path, tmp_path / "evalset.jsonl"
    ga.EVALSET.write_text("{}\n", encoding="utf-8")
    from types import SimpleNamespace as S
    items = [S(q_id=f"t{i}", qtype="table") for i in range(16)] + [S(q_id=f"f{i}", qtype="fact") for i in range(30)] + \
            [S(q_id=f"u{i}", qtype="unanswerable") for i in range(4)]
    s = ga.make_split(items)
    assert len(s["judge"]) == 30 and len(s["blind"]) == 20 and not set(s["judge"]) & set(s["blind"])
    assert sum(q.startswith("t") for q in s["judge"]) == 10 and sum(q.startswith("u") for q in s["blind"]) == 2
