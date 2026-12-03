# 측정 스냅샷(P5, 플랜 v2 '측정 스냅샷과 정답 유효성 점검'): 측정 코퍼스의 문서 버전 목록을 해시로 고정한다.
# 목록 = 문서마다 (doc_id, 규정 판 번호, 시행일, 원문 파일 sha256). 해시 = 목록 JSON(정렬)의 sha256 앞 12자리.
# v2의 모든 측정은 이 스냅샷으로 하고, 그 뒤 변경 감지가 찾은 개정은 기록만 한다.
# 실행: make  → PYTHONPATH=src .venv/bin/python scripts/v2_snapshot.py make --config configs/exp_v2d_e4.yaml
#       확인 → ... v2_snapshot.py verify --config configs/exp_v2d_e4.yaml  (지금 코퍼스가 잠근 스냅샷과 같은지)
import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragkit.config import index_hash, load_config  # noqa: E402

OUT = ROOT / "plan/evidence/P5_snapshot.json"


def version_list(cfg: dict, table: Path) -> list[dict]:
    docs = [l.strip() for l in (ROOT / cfg["corpus"]["docs"]).open(encoding="utf-8") if l.strip() and not l.startswith("#")]
    man = {}
    for p in cfg["corpus"]["manifests"]:
        for r in csv.DictReader((ROOT / p).open(encoding="utf-8")):
            man[r["doc_id"]] = r
    eff = {r["version_seq"]: r["effective_from"] for r in csv.DictReader(table.open(encoding="utf-8"))}
    out = []
    for d in sorted(docs):
        seq = man[d]["page_url"].split("=")[-1]
        out.append({"doc_id": d, "version_seq": seq, "effective_from": eff.get(seq, ""), "sha256": man[d]["sha256"]})
    return out


def snapshot_hash(items: list[dict]) -> str:
    return hashlib.sha256(json.dumps(items, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["make", "verify"])
    ap.add_argument("--config", required=True)
    ap.add_argument("--table", default="data/v2/version_table.csv")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    items = version_list(cfg, ROOT / a.table)
    h = snapshot_hash(items)
    if a.cmd == "make":
        as_of = max(i["effective_from"] for i in items)
        OUT.write_text(json.dumps({"snapshot_hash": h, "config": a.config, "index_hash": index_hash(cfg),
                                   "docs": len(items), "latest_effective_from": as_of, "items": items},
                                  ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(json.dumps({"snapshot_hash": h, "docs": len(items), "index_hash": index_hash(cfg)}))
        return 0
    locked = json.loads(OUT.read_text(encoding="utf-8"))
    same = locked["snapshot_hash"] == h and locked["index_hash"] == index_hash(cfg)
    print(json.dumps({"locked": locked["snapshot_hash"], "now": h, "index_locked": locked["index_hash"],
                      "index_now": index_hash(cfg), "same": same}))
    return 0 if same else 1


if __name__ == "__main__":
    raise SystemExit(main())
