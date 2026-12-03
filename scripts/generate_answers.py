"""생성 모델 선정(R-052)용 답변 생성. P620에서 실행(유료 API 없음).

    .venv/bin/python scripts/generate_answers.py split                       # 질문 나누기(한 번, 커밋)
    .venv/bin/python scripts/generate_answers.py run --config configs/exp_e0_baseline.yaml   # qwen3.6:27b
    .venv/bin/python scripts/generate_answers.py run --config configs/exp_gen_exaone.yaml    # exaone4.0:32b

나누기 규칙(생성 전에 고정): human_v0 50문항을 유형별로 q_id의 sha256 순서로 정렬해 앞쪽을 채점용(30),
나머지를 사람 블라인드용(20)으로. 유형 비율 유지: 표 10/6, 사실 18/12, 무답 2/2.
생성: 검색(설정의 검색기, 상위 top_k) → 문맥 예산 안에서 자름 → Ollama(설정의 digest 확인) → 끝나면 모델 내림.
재현성(I-045): 같은 설정을 콜드 로드에서 같은 순서로 돌리면 답이 글자까지 같다(qwen 50/50 확인). 한 문항만 따로
다시 생성하면 직전 요청의 프롬프트 캐시에 따라 달라질 수 있다. 그래서 실행 시작 전에 모델을 내려 늘 콜드로 시작한다.
출력: results/gen/<run_hash>/answers.jsonl, meta.json (커밋하지 않음)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ragkit import indexer  # noqa: E402
from ragkit.config import check_pinned_models, index_hash, load_config, run_hash  # noqa: E402
from ragkit.evalset import load_evalset  # noqa: E402

EVALSET = ROOT / "data" / "evalset" / "human_v0.jsonl"
SPLIT = ROOT / "data" / "evalset" / "human_v0_split.json"
QUOTA = {"judge": {"table": 10, "fact": 18, "unanswerable": 2}, "blind": {"table": 6, "fact": 12, "unanswerable": 2}}


def make_split(items) -> dict:
    by = {}
    for i in items:
        by.setdefault(i.qtype, []).append(i.q_id)
    out = {"judge": [], "blind": []}
    for qt, ids in by.items():
        ids = sorted(ids, key=lambda q: hashlib.sha256(q.encode()).hexdigest())
        n = QUOTA["judge"][qt]
        if n + QUOTA["blind"][qt] != len(ids):
            raise SystemExit(f"{qt}: 문항 {len(ids)}개가 할당 {n}+{QUOTA['blind'][qt]}와 다름")
        out["judge"] += ids[:n]
        out["blind"] += ids[n:]
    return {"evalset": str(EVALSET.relative_to(ROOT)), "evalset_sha256": hashlib.sha256(EVALSET.read_bytes()).hexdigest(),
            "rule": "유형별 q_id sha256 오름차순, 앞쪽 채점용 / 나머지 사람 블라인드용 (R-052, 생성 전 고정)",
            "quota": QUOTA, "judge": sorted(out["judge"]), "blind": sorted(out["blind"])}


def run(config: str) -> Path:
    from ragkit.generation import OllamaGenerator, build_context, prompt_hash
    from ragkit.retrieval import PgVectorRetriever, make_encoder
    from ragkit.store import dsn_from_env
    cfg = load_config(config)
    if w := check_pinned_models(cfg):
        raise SystemExit("재현성 경고가 있어 실행하지 않음: " + "; ".join(w))
    split = json.loads(SPLIT.read_text(encoding="utf-8"))
    if split["evalset_sha256"] != hashlib.sha256(EVALSET.read_bytes()).hexdigest():
        raise SystemExit("평가셋이 나누기 때와 다름")
    items = load_evalset(EVALSET)
    titles = {r["doc_id"]: f"{r['org']} {r['title']}" for r in indexer.manifest_rows()}
    gen = OllamaGenerator(cfg["generation"])
    gen.check_digest()
    gen.unload()   # 이미 올라가 있던 모델·프롬프트 캐시를 비워 콜드로 시작(I-045)
    # 1) 검색 먼저 전부(임베딩 모델을 내린 뒤 생성 모델을 올려 VRAM을 나눠 쓰지 않음)
    e = cfg["embedding"]
    import torch
    ret = PgVectorRetriever(dsn_from_env(ROOT / ".env"), index_hash(cfg), make_encoder(e["model"], e.get("device", "cuda"), int(e["max_seq_len"])))
    k, budget = int(cfg["retrieval"]["top_k"]), int(cfg["generation"]["context_token_budget"])
    ctx = {}
    for i in items:
        t0 = time.perf_counter()
        chunks = ret.search(i.question, k, i.exclude_docs)   # PgVectorRetriever: 빈 값이면 예전과 같은 SQL
        ctx[i.q_id] = (*build_context(chunks, titles, budget), (time.perf_counter() - t0) * 1000)
    ret.close(); del ret; torch.cuda.empty_cache()
    # 2) 생성
    rows = []
    try:
        for i in items:
            context, used, retr_ms = ctx[i.q_id]
            g = gen.generate(i.question, context)
            rows.append({"q_id": i.q_id, "qtype": i.qtype, "set": "judge" if i.q_id in split["judge"] else "blind",
                         "answer": g.answer, "context_chunk_ids": used, "context_chars": len(context),
                         "retrieval_ms": round(retr_ms, 2), "prompt_eval_count": g.prompt_eval_count, "eval_count": g.eval_count,
                         "total_ms": round(g.total_ms, 1), "load_ms": round(g.load_ms, 1), "prompt_ms": round(g.prompt_ms, 1),
                         "eval_ms": round(g.eval_ms, 1)})
            print(f"{i.q_id} {g.eval_count}tok {g.total_ms/1000:.1f}s", file=sys.stderr)
    finally:
        gen.unload()
    rh = run_hash(cfg)
    out = ROOT / "results" / "gen" / rh
    out.mkdir(parents=True, exist_ok=True)
    (out / "answers.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    meta = {"config": config, "run_hash": rh, "model": cfg["generation"]["model"], "digest": cfg["generation"]["digest"],
            "options": cfg["generation"]["options"], "think": cfg["generation"]["think"], "prompt_hash": prompt_hash(),
            "split_sha256": hashlib.sha256(SPLIT.read_bytes()).hexdigest(), "index_hash": index_hash(cfg), "n": len(rows)}
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(out)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["split", "run"])
    ap.add_argument("--config")
    a = ap.parse_args()
    if a.cmd == "split":
        if SPLIT.exists():
            raise SystemExit("이미 나눔: 바꾸지 않음")
        s = make_split(load_evalset(EVALSET))
        SPLIT.write_text(json.dumps(s, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(SPLIT, len(s["judge"]), len(s["blind"]))
    else:
        run(a.config)
