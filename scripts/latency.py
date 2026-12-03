"""P3 지연 측정: E4 최종 파이프라인(하이브리드 검색 + 리랭크 + qwen 생성)을 dev 150문항에 차례로 실행(R-090).

    .venv/bin/python scripts/latency.py run       # P620 → results/latency/<run_hash>.jsonl, 요약 출력
    .venv/bin/python scripts/latency.py summary <jsonl>
    P7(E5): .venv/bin/python scripts/latency.py run --config configs/exp_v2f_e5_org.yaml \\
            --evalset data/v2/work/evalset/evalset_v2.jsonl --n 141 --seed latency-v2   # dev 141 전부

규칙(측정 전에 고정):
- 문항: evalset-v1 dev 190에서 SEED로 섞은 앞 150(무답 포함). 한 번에 한 질문(동시성 1), 질문 사이 대기 없음.
- 준비 운동: 측정 전 dev에 없는 고정 질문 3개를 같은 경로로 실행하고 버림(모델 로딩 시간 제외).
- 단계: retrieve_ms(질의 임베딩 + 벡터 정확 검색 + Kiwi BM25 + RRF), rerank_ms(후보 20 Cross-Encoder),
  generate_ms(Ollama 응답까지, 모델이 이미 올라간 상태), total_ms = 세 단계 + 문맥 구성.
- 보고: 단계별 p50·p95·최대(ms). p95는 최근접 순위(ceil(0.95·n)번째).
- 환경: P620 RTX 3090 한 장, 같은 GPU에 다른 프로세스가 있으면 기록(nvidia-smi).
"""
from __future__ import annotations

import argparse
import json
import math
import random
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragkit import indexer  # noqa: E402
from ragkit.config import check_pinned_models, load_config, run_hash  # noqa: E402

CONFIG = ROOT / "configs" / "exp_e4_rerank.yaml"
EVALSET = ROOT / "data" / "evalset" / "evalset_v1.jsonl"
SEED = "latency-v1"
N = 150
WARMUP = ["출장비 지급 기준은?", "연차휴가 일수는?", "보수 지급일은 언제인가?"]


def pct(xs: list[float], p: float) -> float:
    s = sorted(xs)
    return s[max(0, math.ceil(p * len(s)) - 1)]


def summary(rows: list[dict]) -> dict:
    out = {"n": len(rows)}
    for k in ("retrieve_ms", "rerank_ms", "generate_ms", "total_ms"):
        xs = [r[k] for r in rows]
        out[k] = {"p50": round(pct(xs, .5), 1), "p95": round(pct(xs, .95), 1), "max": round(max(xs), 1)}
    return out


def summary_rr(rows: list[dict]) -> dict:
    """P7 기준 (5) '검색+리랭크 500ms'는 문항마다 두 단계를 더한 값의 p95로 본다."""
    xs = [r["retrieve_ms"] + r["rerank_ms"] for r in rows]
    return {"p50": round(pct(xs, .5), 1), "p95": round(pct(xs, .95), 1), "max": round(max(xs), 1)}


def gpu_procs() -> str:
    try:
        return subprocess.run(["nvidia-smi", "--query-compute-apps=pid,process_name,used_memory", "--format=csv,noheader"],
                              capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception as e:  # noqa: BLE001
        return f"확인 실패: {e}"


def run(config: Path = CONFIG, evalset: Path = EVALSET, n: int = N, seed: str = SEED) -> Path:
    from ragkit.generation import OllamaGenerator, build_context
    from ragkit.runner import _build_base_retriever
    from ragkit.retrieval import RerankRetriever, make_reranker
    cfg = load_config(config)
    if w := check_pinned_models(cfg):
        raise SystemExit("재현성 경고: " + "; ".join(w))
    items = [json.loads(l) for l in evalset.read_text(encoding="utf-8").splitlines() if l.strip()]
    dev = sorted((i for i in items if i["split"] == "dev"), key=lambda i: i["q_id"])
    random.Random(seed).shuffle(dev)
    qs = dev[:n]
    titles = {r["doc_id"]: f"{r['org']} {r['title']}" for r in indexer.manifest_rows()}
    rr = cfg["retrieval"]["rerank"]
    base = _build_base_retriever(cfg, ROOT)
    first = base
    if cfg["retrieval"].get("org_filter", {}).get("enabled"):   # E5: 기관 인식·필터 시간은 retrieve_ms에 들어감
        from ragkit.orgs import OrgFilterRetriever
        from ragkit.runner import corpus_org_map
        first = OrgFilterRetriever(base, corpus_org_map(cfg, ROOT))
    score_pairs, _ = make_reranker(rr["model"], cfg["embedding"].get("device", "cuda"), int(rr["max_length"]), rr.get("revision"))
    reranker = RerankRetriever(base, score_pairs, int(rr["candidates"]))
    keep, budget = int(rr["keep"]), int(cfg["generation"]["context_token_budget"])
    gen = OllamaGenerator(cfg["generation"])
    gen.check_digest()
    procs_before = gpu_procs()

    def one(question: str) -> dict:
        t0 = time.perf_counter()
        cands = first.search(question, reranker.n)
        t1 = time.perf_counter()
        scores = score_pairs(question, [c.text for c in cands])
        ranked = [c for c, _ in sorted(zip(cands, scores), key=lambda x: (-float(x[1]), x[0].chunk_id))][:keep]
        t2 = time.perf_counter()
        context, _ = build_context(ranked, titles, budget)
        t3 = time.perf_counter()
        g = gen.generate(question, context)
        t4 = time.perf_counter()
        return {"retrieve_ms": (t1 - t0) * 1e3, "rerank_ms": (t2 - t1) * 1e3, "generate_ms": (t4 - t3) * 1e3,
                "total_ms": (t4 - t0) * 1e3, "ollama_total_ms": g.total_ms, "ollama_load_ms": g.load_ms,
                "prompt_tokens": g.prompt_eval_count, "output_tokens": g.eval_count}

    rows = []
    try:
        for q in WARMUP:
            one(q)
        for it in qs:
            r = one(it["question"])
            r["q_id"] = it["q_id"]
            rows.append(r)
            print(it["q_id"], f"{r['total_ms']:.0f}ms", file=sys.stderr)
    finally:
        gen.unload()
        if hasattr(base, "close"):
            base.close()
    out = ROOT / "results" / "latency"
    out.mkdir(parents=True, exist_ok=True)
    p = out / f"{run_hash(cfg)}.jsonl"
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    meta = {"run_hash": run_hash(cfg), "n": len(rows), "seed": seed, "evalset": str(evalset.relative_to(ROOT)) if evalset.is_absolute() else str(evalset), "gpu_procs_before": procs_before, "gpu_procs_after": gpu_procs(),
            "summary": summary(rows), "retrieve_plus_rerank_ms": summary_rr(rows), "max_ollama_load_ms": round(max(r["ollama_load_ms"] for r in rows), 1)}
    (out / f"{run_hash(cfg)}.meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False, indent=1))
    return p


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "summary"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--config", default=str(CONFIG))
    ap.add_argument("--evalset", default=str(EVALSET))
    ap.add_argument("--n", type=int, default=N)
    ap.add_argument("--seed", default=SEED)
    a = ap.parse_args()
    if a.cmd == "run":
        run(Path(a.config), Path(a.evalset), a.n, a.seed)
    else:
        rows = [json.loads(l) for l in Path(a.args[0]).read_text(encoding="utf-8").splitlines()]
        print(json.dumps(summary(rows), ensure_ascii=False, indent=1))
