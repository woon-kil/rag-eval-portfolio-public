"""P1 산출물 '파서 비교표'(R-048): 등록된 파서를 하나씩 단독(대체 없이)으로 정답 쪽에 채점한다.

    .venv/bin/python scripts/compare_parsers.py            # gold-v2, gold-v1 둘 다
    → results/parse_compare/<코드 지문>/compare.json, 표 Markdown은 표준 출력과 compare.md

규칙은 measure_parse.score_pages와 ragkit.parse_eval 그대로(기준1 측정과 같은 채점). 실행할 수 없는 파서
(예: LibreOffice가 없는 환경)는 '미측정'으로 표시하고 점수를 0으로 섞지 않는다.
"""
from __future__ import annotations

import json
import platform
import statistics
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from measure_parse import FILES, GOLD, score_pages  # noqa: E402
from ragkit import parse_eval as PE  # noqa: E402
from ragkit.config import index_hash, load_config  # noqa: E402
from ragkit.parsers import REGISTRY, ParserUnavailable  # noqa: E402

FORMATS = ("hwp", "hwpx", "pdf")


def available(adapter, ext: str) -> str | None:
    """실행 가능하면 None, 아니면 이유. 정답 문서 하나를 실제로 파싱해 본다."""
    sel = json.loads((GOLD / "selection.json").read_text(encoding="utf-8"))
    d = next(d for d in sel["docs"] if d["ext"] == ext and d.get("pages"))
    try:
        adapter.parse(FILES / f"{d['doc_id']}.{ext}", d["doc_id"])
    except ParserUnavailable as exc:
        return str(exc)
    except Exception:  # 문서 단위 실패는 채점에서 실패로 센다
        return None
    return None


def compare(golds=("gold-v2", "gold-v1")) -> dict:
    for g in golds:
        subprocess.run([sys.executable, str(ROOT / "scripts" / "gold_review.py"), "check", g], check=True)
    rows = []
    for name, cls in sorted(REGISTRY.items()):
        adapter = cls()
        for ext in FORMATS:
            if f".{ext}" not in adapter.extensions:
                continue
            why = available(adapter, ext)
            row = {"parser": name, "format": ext, "unavailable": why, "by_gold": {}}
            if why is None:
                for g in golds:
                    _, pages, parsers, secs = score_pages([adapter], g, only_ext=ext, verbose=False)
                    agg = PE.aggregate(pages)[ext]
                    agg["failed_docs"] = sum(v is None for v in parsers.values())
                    agg["docs"] = len(parsers)
                    agg["sec_per_doc_median"] = round(statistics.median(secs.values()), 3)
                    row["by_gold"][g] = agg
            rows.append(row)
    cfg = load_config(ROOT / "configs" / "base.yaml")
    return {"index_hash_of_base": index_hash(cfg), "chain": cfg["parser"]["chain"],
            "thresholds": PE.THRESHOLDS, "machine": platform.platform(), "rows": rows}


def to_md(res: dict) -> str:
    f3 = lambda x: f"{x:.3f}"
    out = ["| 형식 | 파서 | 정답 | 문서(실패) | 텍스트 | 표 TEDS | 숫자 | 정렬 실패 | 판정 | 문서당 초(중앙값) |",
           "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in sorted(res["rows"], key=lambda r: (FORMATS.index(r["format"]), r["parser"])):
        if r["unavailable"]:
            out.append(f"| {r['format'].upper()} | {r['parser']} | - | - | - | - | - | - | 미측정 | {r['unavailable']} |")
            continue
        for g, a in r["by_gold"].items():
            out.append(f"| {r['format'].upper()} | {r['parser']} | {g} | {a['docs']}({a['failed_docs']}) | {f3(a['text_similarity'])} | "
                       f"{f3(a['teds']) if a['teds'] is not None else '-'} | {f3(a['numeric_recall'])} | {a['align_failed']} | "
                       f"{'통과' if a['passed'] else '미달'} | {a['sec_per_doc_median']} |")
    return "\n".join(out)


if __name__ == "__main__":
    res = compare()
    out = ROOT / "results" / "parse_compare" / res["index_hash_of_base"]
    out.mkdir(parents=True, exist_ok=True)
    (out / "compare.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    md = to_md(res)
    (out / "compare.md").write_text(md + "\n", encoding="utf-8")
    print(md)
    print(out)
