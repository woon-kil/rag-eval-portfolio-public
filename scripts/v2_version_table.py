# 문서 버전 테이블(P5 산출물, 플랜 v2 '개정 관리'): 규정마다 판 번호와 효력 기간을 적는다.
# effective_to = 다음 판의 시행일(끝 경계 미포함), 현재 판은 비움. 코퍼스에 든 판이면 doc_id를 붙인다.
# 원천: data/v2/version_history.json(연혁 메타데이터). 출력: data/v2/version_table.csv
# 실행: PYTHONPATH=src .venv/bin/python scripts/v2_version_table.py --config configs/exp_v2d_e4.yaml
import argparse
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragkit.config import load_config  # noqa: E402


def iso(d: str) -> str:
    p = re.findall(r"\d+", d or "")
    return f"{int(p[0]):04d}-{int(p[1]):02d}-{int(p[2]):02d}" if len(p) >= 3 else ""


def rows_for(rule_seq: str, versions: list[dict], docs_by_seq: dict) -> list[dict]:
    """최신순 판 목록 → 효력 기간 행(오래된 판부터)."""
    out = []
    chron = list(reversed(versions))
    for k, v in enumerate(chron):
        nxt = chron[k + 1] if k + 1 < len(chron) else None
        out.append({"rule_key": rule_seq, "title": re.sub(r"^\d+\.\s*", "", v["text"]).split(" [")[0],
                    "version_seq": v["seq"], "kind": v.get("kind", ""), "effective_from": iso(v["eff"]),
                    "effective_to": iso(nxt["eff"]) if nxt else "", "is_current": nxt is None,
                    "corpus_doc_ids": " ".join(sorted(docs_by_seq.get(v["seq"], [])))})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--history", default="data/v2/version_history.json")
    ap.add_argument("--out", default="data/v2/version_table.csv")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    docs = {l.strip() for l in (ROOT / cfg["corpus"]["docs"]).open(encoding="utf-8") if l.strip() and not l.startswith("#")}
    by_seq = {}
    for p in cfg["corpus"]["manifests"]:
        for r in csv.DictReader((ROOT / p).open(encoding="utf-8")):
            if r["doc_id"] in docs:
                by_seq.setdefault(r["page_url"].split("=")[-1], []).append(r["doc_id"])
    H = json.loads((ROOT / a.history).read_text(encoding="utf-8"))
    rows = [row for s, v in sorted(H.items()) if s in by_seq for row in rows_for(s, v["versions"], by_seq)]
    with (ROOT / a.out).open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(json.dumps({"rules": len({r["rule_key"] for r in rows}), "versions": len(rows),
                      "corpus_versions": sum(1 for r in rows if r["corpus_doc_ids"]),
                      "corpus_not_current": sum(1 for r in rows if r["corpus_doc_ids"] and not r["is_current"])}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
