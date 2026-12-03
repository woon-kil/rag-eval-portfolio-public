"""P1 기준1 측정: 정답 gold-v1 30쪽 대비 설정 파서 체인의 텍스트 유사도·표 TEDS·숫자 토큰(형식별 판정).

규칙은 ragkit.parse_eval에 고정. 측정 전에 정답 해시를 확인하고 다르면 중단한다.
출력: results/parse_eval/<index_hash>/<정답 버전>/pages.json, summary.json (results/는 커밋하지 않음)

사용: .venv/bin/python scripts/measure_parse.py [--config configs/base.yaml] [--gold gold-v1|gold-v2]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ragkit import parse_eval as PE  # noqa: E402
from ragkit.config import index_hash, load_config  # noqa: E402
from ragkit.parsers import BlockType, build_adapters, parse_with_fallback  # noqa: E402

GOLD = ROOT / "data" / "gold"
FILES = ROOT / "data" / "raw" / "lawgo" / "files"


def blocks_of(doc, page: int | None = None) -> list[tuple[str, str]]:
    out = []
    for b in doc.blocks:
        if page is not None and b.page != page:
            continue
        out.append(("table" if b.type == BlockType.TABLE else "text", b.text))
    return out


def score_pages(adapters, gold: str, only_ext: str | None = None, verbose: bool = True):
    """정답 쪽들을 주어진 파서(체인)로 채점. (잠금, 쪽 점수 목록, 문서별 사용 파서, 문서별 파싱 초) 반환.
    only_ext를 주면 그 형식 문서만. 정답 해시 확인은 호출하는 쪽에서(gold_review check)."""
    import time
    sys.path.insert(0, str(ROOT / "scripts"))
    from gold_review import lock_files, lock_path
    lock = json.loads(lock_path(gold).read_text(encoding="utf-8"))
    gold_file = {k: GOLD / rel for k, (rel, _) in lock_files(lock).items()}
    sel = json.loads((GOLD / "selection.json").read_text(encoding="utf-8"))
    pages, parsers, secs = [], {}, {}
    for d in sel["docs"]:
        if not d.get("pages") or (only_ext and d["ext"] != only_ext):
            continue
        t0 = time.perf_counter()
        res = parse_with_fallback(FILES / f"{d['doc_id']}.{d['ext']}", d["doc_id"], adapters)
        secs[d["doc_id"]] = time.perf_counter() - t0
        doc = res.document
        parsers[d["doc_id"]] = doc.parser if doc else None
        paged = bool(doc and doc.blocks and all(b.page is not None for b in doc.blocks))
        whole = PE.build_doc(blocks_of(doc)) if doc else None
        for p in d["pages"]:
            key = f"{d['doc_id']}_p{p}"
            gold_md = gold_file[key].read_text(encoding="utf-8")
            if doc is None:
                s = PE.score_page(key, d["ext"], gold_md, None, [])
            elif paged:
                pd = PE.build_doc(blocks_of(doc, p))
                s = (PE.score_page(key, d["ext"], gold_md, *PE.span_content(pd, 0, len(pd.norm)))
                     if pd.norm else PE.score_page(key, d["ext"], gold_md, None, []))
            else:
                s = PE.score_page_from_doc(key, d["ext"], gold_md, whole)
            pages.append(s)
            if verbose:
                print(f"{d['ext']:4} {key[-26:]} 정렬{'O' if s.aligned else 'X'} 텍스트 {s.text_similarity:.3f} "
                      f"표 {[round(t, 3) for t in s.teds]} 숫자 {s.num_found}/{s.num_total}", file=sys.stderr)
    return lock, pages, parsers, secs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "configs" / "base.yaml"))
    ap.add_argument("--gold", default="gold-v2", help="정답 동결본 버전(gold-v1, gold-v2)")
    args = ap.parse_args()
    subprocess.run([sys.executable, str(ROOT / "scripts" / "gold_review.py"), "check", args.gold], check=True)
    lock, pages, parsers, _ = score_pages(build_adapters(load_config(args.config)["parser"]["chain"]), args.gold)
    cfg = load_config(args.config)
    summary = {"gold": lock["version"], "index_hash": index_hash(cfg), "config": args.config,
               "thresholds": PE.THRESHOLDS, "parsers": parsers, "by_format": PE.aggregate(pages)}
    out = ROOT / "results" / "parse_eval" / index_hash(cfg) / lock["version"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "pages.json").write_text(json.dumps([asdict(p) for p in pages], ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary["by_format"], ensure_ascii=False, indent=1))
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
