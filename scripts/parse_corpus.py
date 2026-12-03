"""수집 문서 전체를 설정의 파서 체인으로 파싱하고 결과·성공률을 남긴다 (P1 '파싱 성공률').

입력: data/manifests/lawgo.csv (dup_of가 있는 행은 제외), data/raw/lawgo/files/
출력: data/parsed/<index_hash>/<doc_id>.md, results.jsonl, report.json  (data/parsed는 git 제외)

성공 판정
- 대상: manifest에서 dup_of·exclude가 없는 문서(exclude된 문서도 파싱은 하되 성공률 분모에서 뺀다)
- 체인 성공: parse_with_fallback 결과가 ok 또는 fallback
- 실질 성공: 체인 성공이면서 본문이 MIN_CHARS자 이상. 짧은 문서가 실제로 짧은지는 검증 단계에서 원본과 대조한다.
표 블록 수도 센다. 텍스트 전용 파서(hwp5txt)는 표 구조를 잃으므로 표 품질 측정에는 쓸 수 없다.

사용: .venv/bin/python scripts/parse_corpus.py [--config configs/base.yaml]
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ragkit.config import index_hash, load_config  # noqa: E402
from ragkit.parsers import BlockType, build_adapters, parse_with_fallback  # noqa: E402

MANIFEST = ROOT / "data" / "manifests" / "lawgo.csv"
FILES = ROOT / "data" / "raw" / "lawgo" / "files"
MIN_CHARS = 20


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "configs" / "base.yaml"))
    args = ap.parse_args()
    cfg = load_config(args.config)
    chain = cfg["parser"]["chain"]
    out_dir = ROOT / "data" / "parsed" / index_hash(cfg)
    out_dir.mkdir(parents=True, exist_ok=True)
    adapters = build_adapters(chain)

    all_rows = [r for r in csv.DictReader(MANIFEST.open(encoding="utf-8")) if not r.get("dup_of")]
    excluded = {r["doc_id"]: r["exclude"] for r in all_rows if r.get("exclude")}
    rows = all_rows
    results = []
    for r in rows:
        path = FILES / f"{r['doc_id']}.{r['ext']}"
        t0 = time.perf_counter()
        res = parse_with_fallback(path, r["doc_id"], adapters)
        secs = time.perf_counter() - t0
        doc = res.document
        md = doc.to_markdown() if doc else ""
        if doc:
            (out_dir / f"{r['doc_id']}.md").write_text(md, encoding="utf-8")
        tables = sum(1 for b in doc.blocks if b.type == BlockType.TABLE) if doc else 0
        results.append({"doc_id": r["doc_id"], "ext": r["ext"], "org": r["org"], "status": res.status.value,
                        "parser": next((n for n, m in res.tried if m == "ok"), None), "tried": res.tried,
                        "blocks": len(doc.blocks) if doc else 0, "table_blocks": tables, "chars": len(md),
                        "seconds": round(secs, 3)})
        print(f"{res.status.value:8} {r['ext']:4} {len(md):7}자 표{tables:3} {r['doc_id']}", file=sys.stderr)

    for x in results:
        x["excluded"] = excluded.get(x["doc_id"], "")
    with (out_dir / "results.jsonl").open("w", encoding="utf-8") as f:
        for x in results:
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
    results_all, results = results, [x for x in results if not x["excluded"]]
    n = len(results)
    chain_ok = [x for x in results if x["status"] in ("ok", "fallback")]
    real_ok = [x for x in chain_ok if x["chars"] >= MIN_CHARS]
    report = {
        "config": args.config, "index_hash": index_hash(cfg), "chain": chain, "docs": n,
        "chain_success": len(chain_ok), "chain_success_rate": round(len(chain_ok) / n, 4),
        "real_success": len(real_ok), "real_success_rate": round(len(real_ok) / n, 4), "min_chars": MIN_CHARS,
        "by_status": Counter(x["status"] for x in results),
        "by_parser": Counter(x["parser"] or "-" for x in results),
        "by_ext": {e: {"docs": sum(1 for x in results if x["ext"] == e),
                       "real_success": sum(1 for x in real_ok if x["ext"] == e),
                       "docs_with_table_blocks": sum(1 for x in results if x["ext"] == e and x["table_blocks"])}
                   for e in sorted({x["ext"] for x in results})},
        "failures": [{"doc_id": x["doc_id"], "tried": x["tried"], "chars": x["chars"]}
                     for x in results if x not in real_ok],
        "excluded": excluded,
        "shortest": sorted(({"doc_id": x["doc_id"], "chars": x["chars"]} for x in results), key=lambda d: d["chars"])[:5],
        "seconds_total": round(sum(x["seconds"] for x in results_all), 1),
    }
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("index_hash", "docs", "chain_success_rate", "real_success_rate",
                                              "by_status", "by_parser", "by_ext", "excluded", "shortest",
                                              "seconds_total")},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
