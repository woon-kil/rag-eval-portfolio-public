"""P3 생성 평가: 정답 문맥(게이트 조건 (나)) · E0 검색 · E4 검색으로 답을 만들고 고정 채점표로 LLM 채점.

    .venv/bin/python scripts/gen_eval.py gen gold|e0|e4              # P620: qwen 답 생성 → results/gen/<mode>/answers.jsonl
    .venv/bin/python scripts/gen_eval.py prepare gold|e0|e4          # 맥북: 채점 배치 입력 + 최악 비용(호출 없음)
    .venv/bin/python scripts/gen_eval.py smoke|submit <TAG> --cap N --approval R-0xx
    .venv/bin/python scripts/gen_eval.py fetch <TAG>
    .venv/bin/python scripts/gen_eval.py report                      # 모드별 정확성·근거 충실성, E4−E0 짝지은 부트스트랩

규칙(결과 보기 전에 고정, R-087):
- 대상: evalset-v1 dev. e0·e4는 190문항 전부(무답 16 포함), gold는 답 있는 174문항.
- 생성: 각 설정의 generation 그대로(qwen3.6:27b 고정 digest, think false, temperature 0, seed 42, 문맥 예산 3,000토큰).
  · e0: E0 run cb4510b1dee0 상위 10을 순위대로, 예산 안에서(검색을 다시 하지 않음).
  · e4: E4 run a4cbf0f4fa88의 다시 매긴 상위 keep=5를 순위대로, 예산 안에서.
  · 검색 run에는 답 있는 문항만 기록되므로, 무답 16문항은 같은 설정의 검색기(runner.build_retriever)로 이 단계에서 검색(I-052).
  · gold: E2/E4 색인(bcd0c8bef0a3)에서 정답 문서의 청크 중 판정 v4(is_hit)로 근거를 담은 첫 청크(ord 순) 하나만.
    찾지 못한 문항은 제외하고 수를 보고한다.
- 채점: src/ragkit/judge.py(RUBRIC·SCHEMA, rubric_hash 07d2ca83c787) 그대로, gpt-6.1-sol Batch. 채점자는 모드를 모름
  (요청 본문에 모드 정보 없음, custom_id는 해시, 순서는 섞음).
- 지표: 정확성 점수(correct 1·partial 0.5·incorrect 0) 평균, 정답률(correct 비율), 근거 충실(grounded) 비율.
  E4−E0은 같은 문항끼리 짝지은 부트스트랩 10,000회 95% CI. gold는 검색 오류가 없는 상한(생성·채점 오류만 남음).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragkit import api_cost, indexer  # noqa: E402
from ragkit import judge as J  # noqa: E402
from ragkit.config import check_pinned_models, load_config  # noqa: E402
from ragkit.metrics import RetrievedChunk, is_hit  # noqa: E402

EVALSET = ROOT / "data" / "evalset" / "evalset_v1.jsonl"
OUT = ROOT / "results" / "gen"
LEDGER = ROOT / "plan" / "evidence" / "api_spend.jsonl"
GOLD_INDEX = "bcd0c8bef0a3"
MODES = {
    "e0": {"config": "configs/exp_e0_v1.yaml", "run": "cb4510b1dee0_dev", "top": 10},
    "e4": {"config": "configs/exp_e4_rerank.yaml", "run": "a4cbf0f4fa88_dev", "top": 5},
    "gold": {"config": "configs/exp_e4_rerank.yaml", "run": None, "top": 1},
    # P4 test split 1회(R-098): 최종 설정 E4. run은 실행 시점 코드의 run_hash로 정해진다(results/<run_hash>_test)
    "e4_test": {"config": "configs/exp_e4_rerank.yaml", "run": "auto", "top": 5, "split": "test"},
}
B = 10000
_spec = importlib.util.spec_from_file_location("ja", ROOT / "scripts" / "judge_answers.py")
ja = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(ja)


def dev_items(split: str = "dev") -> dict:
    rows = [json.loads(l) for l in EVALSET.read_text(encoding="utf-8").splitlines() if l.strip()]
    return {r["q_id"]: r for r in rows if r["split"] == split}


def mode_split(mode: str) -> str:
    return MODES[mode].get("split", "dev")


def chunks_of(index_hash: str) -> dict:
    p = ROOT / "data" / "index" / index_hash / "chunks.jsonl"
    return {c["chunk_id"]: c for c in map(json.loads, p.read_text(encoding="utf-8").splitlines())}


def gold_chunk(item: dict, by_doc: dict) -> dict | None:
    for c in sorted(by_doc.get(item["doc_id"], []), key=lambda c: c["ord"]):
        if is_hit(RetrievedChunk(c["chunk_id"], c["doc_id"], c["text"]), item["doc_id"], item["evidence"], answer=item["answer"]):
            return c
    return None


def gen(mode: str) -> Path:
    from ragkit.config import index_hash
    from ragkit.generation import OllamaGenerator, build_context, prompt_hash
    m = MODES[mode]
    cfg = load_config(ROOT / m["config"])
    if w := check_pinned_models(cfg):
        raise SystemExit("재현성 경고: " + "; ".join(w))
    items = dev_items(mode_split(mode))
    if mode_split(mode) == "test":
        from ragkit.plan import require_test_split
        require_test_split()      # 사람 승인(allow-test) 없이는 test를 열지 않는다
    titles = {r["doc_id"]: f"{r['org']} {r['title']}" for r in indexer.manifest_rows()}
    budget = int(cfg["generation"]["context_token_budget"])
    plan: list[tuple[str, list[RetrievedChunk]]] = []
    skipped = []
    run_dir = None
    if mode == "gold":
        ch = chunks_of(GOLD_INDEX)
        by_doc: dict = {}
        for c in ch.values():
            by_doc.setdefault(c["doc_id"], []).append(c)
        for q in sorted(items):
            it = items[q]
            if it["qtype"] == "unanswerable":
                continue
            g = gold_chunk(it, by_doc)
            if g is None:
                skipped.append(q); continue
            plan.append((q, [RetrievedChunk(g["chunk_id"], g["doc_id"], g["text"])]))
    else:
        ch = chunks_of(index_hash(cfg))
        from ragkit.config import run_hash
        run_dir = f"{run_hash(cfg)}_test" if m["run"] == "auto" else m["run"]
        top = {r["q_id"]: r["top_chunk_ids"] for r in map(json.loads, (ROOT / "results" / run_dir / "retrieval.jsonl").read_text(encoding="utf-8").splitlines())}
        missing = sorted(q for q in items if q not in top)   # 검색 평가는 답 있는 문항만 기록 → 무답 문항은 같은 검색기로 검색(I-052)
        if missing:
            from ragkit.runner import build_retriever
            r_ = build_retriever(cfg, ROOT)
            try:
                for q in missing:
                    top[q] = [c.chunk_id for c in r_.search(items[q]["question"], int(cfg["retrieval"].get("top_k", 10)))]
            finally:
                if hasattr(r_, "close"):
                    r_.close()
            print("무답 문항 검색", len(missing), file=sys.stderr)
        for q in sorted(items):
            plan.append((q, [RetrievedChunk(c, ch[c]["doc_id"], ch[c]["text"]) for c in top[q][:m["top"]]]))
    g_ = OllamaGenerator(cfg["generation"])
    g_.check_digest(); g_.unload()
    rows = []
    try:
        for q, cs in plan:
            context, used = build_context(cs, titles, budget)
            r = g_.generate(items[q]["question"], context)
            rows.append({"q_id": q, "answer": r.answer, "context": context, "context_chunk_ids": used,
                         "prompt_eval_count": r.prompt_eval_count, "total_ms": round(r.total_ms, 1)})
            print(q, f"{r.total_ms/1000:.1f}s", file=sys.stderr)
    finally:
        g_.unload()
    out = OUT / mode
    out.mkdir(parents=True, exist_ok=True)
    (out / "answers.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    meta = {"mode": mode, "split": mode_split(mode), "config": m["config"], "run": run_dir if mode != "gold" else None, "top": m["top"], "gold_index": GOLD_INDEX if mode == "gold" else None,
            "model": cfg["generation"]["model"], "digest": cfg["generation"]["digest"], "prompt_hash": prompt_hash(),
            "evalset_sha256": hashlib.sha256(EVALSET.read_bytes()).hexdigest(), "n": len(rows), "skipped_no_gold_chunk": skipped}
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(out, len(rows), "건, 정답 청크 못 찾음", len(skipped))
    return out


def blind_id(mode: str, q: str) -> str:
    return hashlib.sha256(f"gen-eval\x1f{mode}\x1f{q}".encode()).hexdigest()[:16]


def prepare(mode: str) -> str:
    d = OUT / mode
    rows, items = [json.loads(l) for l in (d / "answers.jsonl").read_text(encoding="utf-8").splitlines()], dev_items(mode_split(mode))
    lines = [{"custom_id": blind_id(mode, r["q_id"]), "method": "POST", "url": "/v1/responses",
              "body": J.request_body(J.user_text(items[r["q_id"]]["question"], items[r["q_id"]]["answer"],
                                                 items[r["q_id"]]["evidence"], r["context"], r["answer"]))} for r in rows]
    tag = hashlib.sha256((J.rubric_hash() + (d / "answers.jsonl").read_text(encoding="utf-8")).encode()).hexdigest()[:12]
    random.Random(tag).shuffle(lines)
    out = OUT / "judge" / tag
    out.mkdir(parents=True, exist_ok=True)
    (out / "batch_input.jsonl").write_text("\n".join(json.dumps(l, ensure_ascii=False) for l in lines) + "\n", encoding="utf-8")
    texts = [json.dumps(l["body"], ensure_ascii=False) for l in lines]
    worst = {k: api_cost.worst_case_usd(J.JUDGE_MODEL, k, texts, J.MAX_OUTPUT_TOKENS) for k in ("batch", "standard")}
    plan = {"tag": tag, "mode": mode, "n": len(lines), "rubric_hash": J.rubric_hash(), "judge_model": J.JUDGE_MODEL,
            "answers_sha256": hashlib.sha256((d / "answers.jsonl").read_bytes()).hexdigest(), "worst_case": worst,
            "price_source": api_cost.PRICES[J.JUDGE_MODEL]["source"],
            "id_map": {blind_id(mode, r["q_id"]): r["q_id"] for r in rows}}
    (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in plan.items() if k != "id_map"}, ensure_ascii=False, indent=1))
    return tag


def smoke(tag: str, cap: float, approval: str) -> None:
    out = OUT / "judge" / tag
    line = json.loads((out / "batch_input.jsonl").read_text(encoding="utf-8").splitlines()[0])
    worst = api_cost.worst_case_usd(J.JUDGE_MODEL, "standard", [json.dumps(line["body"], ensure_ascii=False)], J.MAX_OUTPUT_TOKENS)
    api_cost.check_budget(worst["usd_upper"], cap, LEDGER, approval)
    resp = ja.client().responses.create(**line["body"]).model_dump()
    g, u = J.parse_output(resp)
    cost = api_cost.usd(J.JUDGE_MODEL, "standard", u.get("input_tokens", 0), u.get("output_tokens", 0))
    api_cost.record(LEDGER, {"date": time.strftime("%Y-%m-%d %H:%M"), "approval": approval, "purpose": f"생성 평가 채점 형식 확인 1건({tag})",
                             "mode": "standard", "requests": 1, "usd_upper": worst["usd_upper"], "input_tokens": u.get("input_tokens", 0),
                             "output_tokens": u.get("output_tokens", 0), "usd_actual": round(cost, 6)})
    print("형식", "정상" if g else "실패", "| 토큰", u.get("input_tokens"), u.get("output_tokens"), "| 비용 $", round(cost, 5))


def submit(tag: str, cap: float, approval: str) -> None:
    out = OUT / "judge" / tag
    if (out / "batch.json").exists():
        raise SystemExit("이미 제출함")
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    left = api_cost.check_budget(plan["worst_case"]["batch"]["usd_upper"], cap, LEDGER, approval)
    c = ja.client()
    f = c.files.create(file=(out / "batch_input.jsonl").open("rb"), purpose="batch")
    b = c.batches.create(input_file_id=f.id, endpoint="/v1/responses", completion_window="24h", metadata={"tag": tag, "approval": approval})
    (out / "batch.json").write_text(json.dumps({"batch_id": b.id, "approval": approval, "cap": cap, "left_before": left,
                                                "submitted": time.strftime("%Y-%m-%d %H:%M")}, indent=1), encoding="utf-8")
    print("제출", b.id, "| 최악 $", plan["worst_case"]["batch"]["usd_upper"], "| 남은 예산 $", left)


def fetch(tag: str) -> None:
    out = OUT / "judge" / tag
    info = json.loads((out / "batch.json").read_text(encoding="utf-8"))
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    c = ja.client()
    b = c.batches.retrieve(info["batch_id"])
    print("상태", b.status, "| 요청", b.request_counts)
    if b.status != "completed" or (out / "judgments.jsonl").exists():
        return
    raw = c.files.content(b.output_file_id).text
    (out / "batch_output.jsonl").write_text(raw, encoding="utf-8")
    rows, tin, tout, bad = [], 0, 0, 0
    for line in raw.splitlines():
        r = json.loads(line)
        g, u = J.parse_output((r.get("response") or {}).get("body") or {})
        tin += u.get("input_tokens", 0); tout += u.get("output_tokens", 0); bad += g is None
        rows.append({"q_id": plan["id_map"][r["custom_id"]], "grade": g, "usage": u})
    (out / "judgments.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")
    cost = api_cost.usd(J.JUDGE_MODEL, "batch", tin, tout)
    api_cost.record(LEDGER, {"date": time.strftime("%Y-%m-%d %H:%M"), "approval": info["approval"],
                             "purpose": f"생성 평가 채점 {plan['mode']} {len(rows)}건({tag})", "mode": "batch", "requests": len(rows),
                             "usd_upper": plan["worst_case"]["batch"]["usd_upper"], "input_tokens": tin, "output_tokens": tout,
                             "usd_actual": round(cost, 6), "batch_id": info["batch_id"], "unparsed": bad})
    print("결과", len(rows), "| 파싱 실패", bad, "| 토큰", tin, tout, "| 실제 비용 $", round(cost, 4))


def judgments(mode: str) -> dict:
    d = OUT / "judge"
    for p in sorted(d.glob("*/plan.json")):
        plan = json.loads(p.read_text(encoding="utf-8"))
        if plan["mode"] == mode and (p.parent / "judgments.jsonl").exists():
            return {r["q_id"]: r["grade"] for r in map(json.loads, (p.parent / "judgments.jsonl").read_text(encoding="utf-8").splitlines()) if r["grade"]}
    return {}


def mean(xs):
    return sum(xs) / len(xs) if xs else float("nan")


def report() -> dict:
    items = {**dev_items("dev"), **dev_items("test")}
    out: dict = {"modes": {}}
    J_ = {m: judgments(m) for m in MODES}
    for m, g in J_.items():
        if not g:
            continue
        groups = {"전체": list(g)}
        for q in g:
            it = items[q]
            groups.setdefault(f"출처:{it['source']}", []).append(q)
            groups.setdefault(f"유형:{it['qtype']}", []).append(q)
        out["modes"][m] = {k: {"n": len(v), "score": round(mean([J.SCORE[g[q]["correctness"]] for q in v]), 3),
                               "correct": round(mean([g[q]["correctness"] == "correct" for q in v]), 3),
                               "grounded": round(mean([bool(g[q]["grounded"]) for q in v]), 3)} for k, v in groups.items()}
    if J_["e0"] and J_["e4"]:
        common = sorted(set(J_["e0"]) & set(J_["e4"]))
        for key, f in (("score", lambda x: J.SCORE[x["correctness"]]), ("grounded", lambda x: float(bool(x["grounded"])))):
            d = [f(J_["e4"][q]) - f(J_["e0"][q]) for q in common]
            rng = random.Random(f"gen-eval-{key}")
            bs = sorted(mean([d[rng.randrange(len(d))] for _ in d]) for _ in range(B))
            out[f"e4_minus_e0_{key}"] = [round(mean(d), 3), round(bs[int(.025 * B)], 3), round(bs[int(.975 * B) - 1], 3), len(common)]
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["gen", "prepare", "smoke", "submit", "fetch", "report"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--cap", type=float)
    ap.add_argument("--approval")
    a = ap.parse_args()
    if a.cmd == "gen":
        gen(a.args[0])
    elif a.cmd == "prepare":
        prepare(a.args[0])
    elif a.cmd in ("smoke", "submit"):
        if a.cap is None or not a.approval:
            raise SystemExit("--cap과 --approval(요청 대장 번호)이 필요함")
        (smoke if a.cmd == "smoke" else submit)(a.args[0], a.cap, a.approval)
    elif a.cmd == "fetch":
        fetch(a.args[0])
    else:
        report()


if __name__ == "__main__":
    main()
