"""P1 산출물 '리랭커 지연·VRAM 실측치'(R-048·R-049). P620(GPU)에서 실행.

    .venv/bin/python scripts/measure_latency.py [--config configs/exp_e0_baseline.yaml] [--reps 3]

질의 하나를 단계별로 잰다: 질의 임베딩(bge-m3) → pgvector 정확 검색(후보 rerank.candidates개) →
Cross-Encoder 리랭킹(후보 전부 한 배치, max_length). 리랭커는 fp16·fp32 두 정밀도로 각각 새로 적재해 잰다.
GPU 시간은 torch.cuda.synchronize() 뒤의 벽시계. 처음 warmup개 질의는 집계에서 뺀다.
리랭킹 뒤 검색 품질은 계산하지 않는다(E4 실험 결과를 미리 보지 않기 위해). 지연·메모리만 기록한다.
출력: results/latency/<run_hash>/latency.json (커밋하지 않음)
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ragkit.config import index_hash, load_config, run_hash  # noqa: E402
from ragkit.evalset import load_evalset  # noqa: E402


def pct(xs: list[float], q: float) -> float:
    """선형 보간 백분위수(q: 0~100)."""
    s = sorted(xs)
    if not s:
        raise ValueError("빈 목록")
    k = (len(s) - 1) * q / 100
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def stats(ms: list[float]) -> dict:
    return {"n": len(ms), "p50": round(pct(ms, 50), 2), "p95": round(pct(ms, 95), 2), "max": round(max(ms), 2),
            "mean": round(sum(ms) / len(ms), 2)}


def gpu_used_mib() -> int:
    out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True, check=True).stdout
    return int(out.split()[0])


# 사람 허락을 받아 받은 커밋(R-049). 받을 때 커밋을 고정해 'main' 참조가 없으므로 오프라인 로드도 커밋으로 한다.
RERANKER_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"


def load_reranker(model_name: str, dtype: str, revision: str = RERANKER_REVISION):
    os.environ["HF_HUB_OFFLINE"] = "1"
    import torch
    from huggingface_hub import snapshot_download
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    path = snapshot_download(model_name, revision=revision, local_files_only=True)
    tok = AutoTokenizer.from_pretrained(path)
    model = AutoModelForSequenceClassification.from_pretrained(path)
    model = (model.half() if dtype == "fp16" else model.float()).to("cuda").eval()
    return tok, model, Path(path).name


def rerank_scores(tok, model, query: str, texts: list[str], max_length: int):
    import torch
    with torch.no_grad():
        enc = tok([[query, t] for t in texts], padding=True, truncation=True, max_length=max_length, return_tensors="pt").to("cuda")
        return model(**enc).logits.view(-1).float().cpu().tolist()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "configs" / "exp_e0_baseline.yaml"))
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--warmup", type=int, default=3)
    a = ap.parse_args()
    import torch
    from ragkit.retrieval import PgVectorRetriever, make_encoder
    from ragkit.store import dsn_from_env

    cfg = load_config(a.config)
    e, rr = cfg["embedding"], cfg["retrieval"]["rerank"]
    k, max_len = int(rr["candidates"]), int(rr["max_length"])
    questions = [i.question for i in load_evalset(ROOT / cfg["evalset"]["path"])]
    base_mib = gpu_used_mib()

    # 1) 질의 임베딩 + 검색 (임베딩 모델만 적재된 상태)
    torch.cuda.reset_peak_memory_stats()
    enc = make_encoder(e["model"], e.get("device", "cuda"), int(e["max_seq_len"]))
    ret = PgVectorRetriever(dsn_from_env(ROOT / ".env"), index_hash(cfg), enc)
    emb_ms, search_ms, cands = [], [], {}
    for rep in range(a.reps):
        for n, q in enumerate(questions):
            torch.cuda.synchronize(); t0 = time.perf_counter()
            v = enc(q)
            torch.cuda.synchronize(); t1 = time.perf_counter()
            cur = ret.conn.cursor()  # 검색기와 같은 SQL을 임베딩과 분리해 잰다
            t3 = time.perf_counter()
            cur.execute(f"WITH s AS MATERIALIZED (SELECT chunk_id, doc_id, text, embedding <=> %s AS d FROM {ret.table}) "
                        f"SELECT chunk_id, doc_id, text, d FROM s ORDER BY d, chunk_id LIMIT %s", (v, k))
            rows = cur.fetchall()
            t4 = time.perf_counter()
            if rep == 0:
                cands[q] = [r[2] for r in rows]
            if n >= a.warmup:
                emb_ms.append((t1 - t0) * 1000); search_ms.append((t4 - t3) * 1000)
    ret.close()
    embed_peak = {"allocated_mib": round(torch.cuda.max_memory_allocated() / 2**20), "reserved_mib": round(torch.cuda.max_memory_reserved() / 2**20),
                  "nvidia_smi_used_mib": gpu_used_mib()}
    del enc, ret
    import gc; gc.collect(); torch.cuda.empty_cache()

    # 2) 리랭킹: 정밀도별로 새로 적재 (임베딩 모델은 내린 상태)
    rerank = {}
    for dtype in ("fp16", "fp32"):
        torch.cuda.reset_peak_memory_stats()
        tok, model, rev = load_reranker(rr["model"], dtype, rr.get("revision", RERANKER_REVISION))
        load_mib = gpu_used_mib()
        ms, ntok = [], []
        for rep in range(a.reps):
            for n, q in enumerate(questions):
                texts = cands[q]
                torch.cuda.synchronize(); t0 = time.perf_counter()
                rerank_scores(tok, model, q, texts, max_len)
                torch.cuda.synchronize(); t1 = time.perf_counter()
                if n >= a.warmup:
                    ms.append((t1 - t0) * 1000)
                if rep == 0:
                    ntok.append(max(len(tok(q, t, truncation=True, max_length=max_len)["input_ids"]) for t in texts))
        rerank[dtype] = {"latency_ms": stats(ms), "model_revision": rev, "pairs_per_query": k, "max_length": max_len,
                         "longest_pair_tokens_p50": pct(ntok, 50), "truncated_queries": sum(t >= max_len for t in ntok),
                         "vram": {"after_load_nvidia_smi_mib": load_mib, "peak_allocated_mib": round(torch.cuda.max_memory_allocated() / 2**20),
                                  "peak_reserved_mib": round(torch.cuda.max_memory_reserved() / 2**20), "end_nvidia_smi_mib": gpu_used_mib()}}
        del tok, model; gc.collect(); torch.cuda.empty_cache()

    out = {"config": a.config, "run_hash": run_hash(cfg), "index_hash": index_hash(cfg), "questions": len(questions),
           "reps": a.reps, "warmup_excluded_per_rep": a.warmup, "gpu": torch.cuda.get_device_name(0), "machine": platform.platform(),
           "gpu_used_before_mib": base_mib, "query_embed_ms": stats(emb_ms), "vector_search_ms": stats(search_ms),
           "embed_vram": embed_peak, "rerank": rerank}
    d = ROOT / "results" / "latency" / run_hash(cfg)
    d.mkdir(parents=True, exist_ok=True)
    (d / "latency.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    print(d)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
