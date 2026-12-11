"""평가 러너: `python -m ragkit.runner --config configs/exp_00_smoke.yaml`

1. 설정을 읽고 index_hash / run_hash를 계산한다.
2. 평가셋(동결본)을 읽고 해시를 기록한다. 평가셋이 바뀌면 비교가 무의미하기 때문이다.
3. 검색기를 만들어 질문마다 상위 k개를 받고, 구간 기반 판정으로 순위를 매긴다.
4. results/<run_hash>/ 아래에 질문별 결과와 요약(신뢰구간 포함)을 저장한다.

생성·LLM 채점 단계는 비용이 들어 별도 명령(P2에서 추가)으로 분리한다.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from .config import check_pinned_models, index_hash, load_config, run_hash
from .plan import require_test_split
from .evalset import EvalItem, load_evalset
from .metrics import JUDGE_VERSION, RetrievedChunk, bootstrap_ci, first_hit_rank, group_bootstrap_ci, hit_at_k, ndcg_at_k, reciprocal_rank_at_k
from .retrieval import (HybridRetriever, search_excluding, InMemoryLexicalRetriever, KiwiBM25Retriever, PgVectorRetriever,
                        RerankRetriever, Retriever, make_encoder, make_reranker)


def file_sha(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:12]


def load_chunks_jsonl(path: str | Path) -> list[RetrievedChunk]:
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            out.append(RetrievedChunk(r["chunk_id"], r["doc_id"], r["text"]))
    return out


def build_retriever(cfg: dict, base_dir: Path, device: str | None = None, rerank_device: str | None = None) -> Retriever:
    """device(임베딩)·rerank_device(리랭커): 모델을 올릴 장치를 설정과 다르게 줄 때(데모).
    설정을 고치면 index_hash가 바뀌므로 따로 받는다."""
    base = _build_base_retriever(cfg, base_dir, device)
    rr = cfg["retrieval"].get("rerank", {})
    if not rr.get("enabled"):
        return _maybe_org_filter(cfg, base_dir, base)
    score_pairs, revision = make_reranker(rr["model"], rerank_device or device or cfg["embedding"].get("device", "cuda"), int(rr["max_length"]),
                                         rr.get("revision"))
    out = RerankRetriever(base, score_pairs, int(rr["candidates"]))
    out.name = f"{base.name}+rerank({rr['model']}@{revision[:12]})"
    return _maybe_org_filter(cfg, base_dir, out)


def corpus_org_map(cfg: dict, base_dir: Path) -> dict[str, str]:
    """설정 코퍼스 문서 → 기관(기관 필터와 '다른 기관 청크 비율' 지표에 씀). 코퍼스 목록이 없으면 빈 값."""
    from .orgs import doc_orgs
    p = cfg.get("corpus", {}).get("docs")
    if not p or not (base_dir / p).exists():
        return {}
    ids = [ln.strip() for ln in (base_dir / p).read_text(encoding="utf-8").splitlines()
           if ln.strip() and not ln.startswith("#")]
    return doc_orgs(base_dir, ids)


def _maybe_org_filter(cfg: dict, base_dir: Path, r: Retriever) -> Retriever:
    if not cfg["retrieval"].get("org_filter", {}).get("enabled"):
        return r
    from .orgs import OrgFilterRetriever
    return OrgFilterRetriever(r, corpus_org_map(cfg, base_dir))


def _build_base_retriever(cfg: dict, base_dir: Path, device: str | None = None) -> Retriever:
    rcfg = cfg["retrieval"]
    backend = rcfg["backend"]
    if backend == "inmemory":
        return InMemoryLexicalRetriever(load_chunks_jsonl(base_dir / rcfg["chunks_path"]))
    if backend in ("pgvector", "hybrid"):
        from .store import dsn_from_env
        e = cfg["embedding"]
        dsn = dsn_from_env(base_dir / ".env")
        vec = PgVectorRetriever(dsn, index_hash(cfg),
                                make_encoder(e["model"], device or e.get("device", "cuda"), int(e["max_seq_len"]), e.get("revision")))
        if backend == "pgvector":
            return vec
        b = rcfg["bm25"]
        if not b.get("enabled") or b.get("scorer", "python_bm25") != "python_bm25":
            raise ValueError("hybrid는 bm25.enabled: true, scorer: python_bm25 이어야 함")
        return HybridRetriever(vec, KiwiBM25Retriever(dsn, index_hash(cfg)),
                               int(rcfg["vector"]["candidates"]), int(b["candidates"]), int(rcfg["rrf_k"]))
    raise NotImplementedError(f"retrieval.backend '{backend}'는 구현되지 않음")


def latency_summary(ms: list[float], warmup: int = 1) -> dict:
    """검색+리랭크 시간 요약. 첫 문항(모델 첫 실행)은 p50·p95에서 뺀다. 측정 환경의 GPU 경합에 따라 변한다."""
    import numpy as np
    body = ms[warmup:] if len(ms) > warmup else ms
    if not body:
        return {"n": 0}
    a = np.array(body)
    return {"n": len(body), "warmup_excluded": min(warmup, len(ms)), "p50_ms": round(float(np.percentile(a, 50)), 1),
            "p95_ms": round(float(np.percentile(a, 95)), 1), "max_ms": round(float(a.max()), 1),
            "first_ms": round(ms[0], 1) if ms else None}


def evaluate_retrieval(items: list[EvalItem], retriever: Retriever, k: int, threshold: float,
                       org_of_doc: dict[str, str] | None = None, latencies: list | None = None) -> list[dict]:
    """latencies를 넘기면 문항마다 검색+리랭크 시간(ms)을 덧붙인다(P11 지연 감시). 결과 행에는 넣지 않아
    retrieval.jsonl은 같은 코드·설정이면 바이트 단위로 그대로다."""
    import time
    from .orgs import norm_org
    org_of_doc = org_of_doc or {}
    records = []
    for item in items:
        if not item.answerable:
            continue  # 무답 질문은 검색 지표에서 제외하고 생성 단계의 거절률로 본다
        t0 = time.perf_counter()
        results = search_excluding(retriever, item.question, k, item.exclude_docs)
        if latencies is not None:
            latencies.append((time.perf_counter() - t0) * 1000)
        rank = first_hit_rank(results, item.doc_id, item.evidence, threshold, answer=item.answer)
        records.append({
            "q_id": item.q_id,
            "qtype": item.qtype,
            "source": item.source,
            "rank": rank,
            "hit@5": hit_at_k(rank, 5),
            "rr@10": reciprocal_rank_at_k(rank, 10),
            "ndcg@10": ndcg_at_k(rank, 10),
            "top_chunk_ids": [c.chunk_id for c in results[:k]],
            "top5_doc_ids": [c.doc_id for c in results[:5]],
            "group": item.meta.get("group", item.doc_id),   # 묶음 부트스트랩 단위(v1은 문서)
        })
        gold = org_of_doc.get(item.doc_id)
        if gold:
            top5 = [org_of_doc.get(c.doc_id) for c in results[:5]]
            # P-019 주 지표: 상위 5 청크 중 질문(정답 문서) 기관이 아닌 기관 청크 비율
            records[-1]["other_org_top5"] = (sum(norm_org(o) != norm_org(gold) for o in top5) / len(top5)) if top5 else 0.0
            if hasattr(retriever, "last_org"):
                pred = retriever.last_org.get(item.question)
                records[-1]["org_pred"] = pred
                records[-1]["org_ok"] = int(pred is not None and norm_org(pred) == norm_org(gold))
    return records


def summarize(records: list[dict], seed: int = 0) -> dict:
    if not records:
        return {"n": 0}
    out = {"n": len(records)}
    for key in ("hit@5", "rr@10", "ndcg@10"):
        ci = bootstrap_ci([r[key] for r in records], seed=seed)
        out[key] = {"mean": round(ci.mean, 4), "ci95": [round(ci.low, 4), round(ci.high, 4)]}
    # v2: 종류별(한 번에 답 = fact·table, 두 단계 = 참조 해결률, 개정 추적) 따로, 묶음 부트스트랩 구간과 함께
    kinds = {"onehop": ("fact", "table"), "twohop": ("twohop",), "revision": ("revision",)}
    if any(r["qtype"] in ("twohop", "revision") for r in records):
        for name, qts in kinds.items():
            sub = [r for r in records if r["qtype"] in qts]
            if sub:
                ci = group_bootstrap_ci([r["hit@5"] for r in sub], [r["group"] for r in sub], seed=seed)
                out[f"hit@5_{name}"] = {"n": len(sub), "groups": len({r["group"] for r in sub}),
                                        "mean": round(ci.mean, 4), "ci95_group": [round(ci.low, 4), round(ci.high, 4)]}
                for source in ("human", "claude_draft", "synthetic"):
                    s2 = [r["hit@5"] for r in sub if r["source"] == source]
                    if s2:
                        out[f"hit@5_{name}"][f"by_source_{source}"] = {"n": len(s2), "mean": round(sum(s2) / len(s2), 4)}
    oo = [r for r in records if "other_org_top5" in r]
    if oo:
        ci = group_bootstrap_ci([r["other_org_top5"] for r in oo], [r["group"] for r in oo], seed=seed)
        out["other_org_top5"] = {"n": len(oo), "mean": round(ci.mean, 4), "ci95_group": [round(ci.low, 4), round(ci.high, 4)],
                                 "items_with_any": sum(r["other_org_top5"] > 0 for r in oo)}
    og = [r for r in records if "org_ok" in r]
    if og:
        out["org_accuracy"] = {"n": len(og), "mean": round(sum(r["org_ok"] for r in og) / len(og), 4),
                               "unrecognized": sum(r["org_pred"] is None for r in og)}
    # 사람 작성 / 합성 질문을 따로 보고한다(합성 질문에서만 오른 개선은 어휘 겹침 효과일 수 있음).
    for source in ("human", "synthetic"):
        sub = [r["hit@5"] for r in records if r["source"] == source]
        if sub:
            out[f"hit@5_{source}"] = {"n": len(sub), "mean": round(sum(sub) / len(sub), 4)}
    return out


class EvalsetLockError(RuntimeError):
    pass


def check_evalset_lock(ev_path: Path, lock: Path | None = None) -> None:
    """동결 평가셋(<이름>.lock.json이 있는 파일, 또는 설정 evalset.lock)은 잠금 해시와 같아야 실행한다.
    동결 뒤 몰래 바뀐 셋으로 잰 수치를 막는다. v2 평가셋은 원문 때문에 커밋하지 않아 잠금 파일이 다른 곳에 있다."""
    lock = lock or ev_path.with_suffix(".lock.json")
    if not lock.exists():
        return
    lk = json.loads(lock.read_text(encoding="utf-8"))
    want = lk.get("sha256") or lk["sha256_public_view"]          # 공개 잠금(재현용 복원본)은 공개 보기 해시
    got = hashlib.sha256(ev_path.read_bytes()).hexdigest()
    if got != want:
        raise EvalsetLockError(f"동결 평가셋이 잠금과 다름: {ev_path.name} sha256 {got[:12]} ≠ 잠금 {want[:12]}")


def run(config_path: str | Path, split: str, out_root: str | Path = "results") -> Path:
    if split == "test":
        # test split은 기준 문서(plan/state.json)가 허가한 경우에만 실행한다.
        require_test_split()
    config_path = Path(config_path)
    base_dir = config_path.parent.parent  # configs/의 상위 = 프로젝트 루트
    cfg = load_config(config_path)
    if split == "holdout":
        from .plan import require_holdout
        require_holdout(cfg.get("name"), Path(out_root))
    for w in check_pinned_models(cfg):
        print(f"[경고] {w}", file=sys.stderr)

    ev_path = base_dir / cfg["evalset"]["path"]
    lock = cfg["evalset"].get("lock")
    if lock and not (base_dir / lock).exists():
        raise EvalsetLockError(f"설정한 잠금 파일이 없음: {lock}")
    check_evalset_lock(ev_path, base_dir / lock if lock else None)
    items = load_evalset(ev_path, split=split)
    retriever = build_retriever(cfg, base_dir)
    k = cfg["retrieval"].get("top_k", 10)
    threshold = cfg["evalset"].get("hit_threshold", 90.0)
    lat: list[float] = []
    records = evaluate_retrieval(items, retriever, k, threshold, corpus_org_map(cfg, base_dir), latencies=lat)

    qvec = getattr(retriever, "query_vectors", {})
    for r, item in zip(records, [i for i in items if i.answerable]):
        if item.question in qvec:
            r["query_vec_sha"] = qvec[item.question]
    if hasattr(retriever, "close"):
        retriever.close()

    rhash = run_hash(cfg)
    out_dir = Path(out_root) / f"{rhash}_{split}"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "retrieval.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", encoding="utf-8")
    summary = {
        "name": cfg.get("name"),
        "split": split,
        "run_hash": rhash,
        "index_hash": index_hash(cfg),
        "evalset_sha": file_sha(ev_path),
        "retriever": retriever.name,
        "judge_version": JUDGE_VERSION,
        "metrics": summarize(records),
        "config": cfg,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "latency.json").write_text(json.dumps(latency_summary(lat), ensure_ascii=False, indent=1), encoding="utf-8")
    m = summary["metrics"]
    if m.get("n"):
        print(f"{cfg.get('name')} [{split}] n={m['n']} Recall@5={m['hit@5']['mean']} "
              f"(95% CI {m['hit@5']['ci95']}) MRR@10={m['rr@10']['mean']} → {out_dir}")
    return out_dir


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="검색 평가 실행")
    p.add_argument("--config", required=True)
    p.add_argument("--split", default="dev", choices=["dev", "holdout", "test"])
    p.add_argument("--out", default="results")
    args = p.parse_args(argv)
    run(args.config, args.split, args.out)


if __name__ == "__main__":
    main()
