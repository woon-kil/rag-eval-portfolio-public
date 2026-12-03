# 변경 감지(P5, 플랜 v2 '개정 관리'): 코퍼스 규정마다 국가법령정보센터 연혁 목록 맨 위 번호를 보고,
# 기준 연혁(data/v2/version_history.json)의 맨 위 번호와 다르면 새 판으로 기록한다. 파일은 받지 않는다(메타데이터만).
# 찾은 개정은 기록만 하고 측정 코퍼스에는 넣지 않는다(측정 스냅샷 잠금 뒤에도 같음).
# 실행: PYTHONPATH=src .venv/bin/python scripts/v2_change_detect.py --config configs/exp_v2d_e4.yaml [--out 파일]
# 예약: P620 crontab 주 1회(P-007), 결과는 data/v2/change_log/(커밋 안 함)
import argparse
import csv
import datetime as dt
import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))
import collect_lawgo as C  # noqa: E402
from ragkit.config import load_config  # noqa: E402

ROW = re.compile(r"schlPubRulViewHst\('(\w)'\s*,\s*'(\d+)'[^)]*\)[^>]*>(.*?)</a>", re.S)
META = re.compile(r"\[시행 ([\d. ]+)\]\s*\[[^,]*,\s*([\d. ]+),\s*([^\]]+)\]")


def parse_history(page: str) -> list[dict]:
    """연혁 목록 HTML → 최신순 판 목록."""
    rows = []
    for _, seq, body in ROW.findall(page):
        txt = re.sub(r"\s+", " ", html.unescape(re.sub("<[^>]+>", "", body))).strip()
        m = META.search(txt)
        rows.append({"seq": seq, "eff": m.group(1).strip() if m else "", "issued": m.group(2).strip() if m else "",
                     "kind": m.group(3).strip() if m else "", "text": txt[:160]})
    return rows


def detect(baseline: dict, current: dict) -> list[dict]:
    """기준과 지금의 맨 위 판 번호가 다른 규정."""
    out = []
    for s, cur in current.items():
        base = (baseline.get(s) or {}).get("versions") or []
        if cur and base and cur[0]["seq"] != base[0]["seq"]:
            new = [v for v in cur if v["seq"] not in {b["seq"] for b in base}]
            out.append({"seq": s, "title": base[0]["text"][:60], "baseline_top": base[0]["seq"],
                        "now_top": cur[0]["seq"], "new_versions": new})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--baseline", default="data/v2/version_history.json")
    ap.add_argument("--out", default="")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    docs = {l.strip() for l in (ROOT / cfg["corpus"]["docs"]).open(encoding="utf-8") if l.strip() and not l.startswith("#")}
    seqs = set()
    for p in cfg["corpus"]["manifests"]:
        for r in csv.DictReader((ROOT / p).open(encoding="utf-8")):
            if r["doc_id"] in docs:
                seqs.add(r["page_url"].split("=")[-1])
    baseline = json.loads((ROOT / a.baseline).read_text(encoding="utf-8"))
    current, errors = {}, []
    for s in sorted(seqs):
        try:
            current[s] = parse_history(C._req(C.BASE + "schlPubRulHstListR.do", {"schlPubRulSeq": s}).decode("utf-8", "replace"))
            if not current[s]:
                errors.append({"seq": s, "error": "연혁 없음"})
        except Exception as exc:   # 한 규정 실패로 전체를 멈추지 않는다
            errors.append({"seq": s, "error": f"{type(exc).__name__}: {exc}"[:200]})
    today = dt.date.today().isoformat()
    report = {"date": today, "baseline": a.baseline, "checked": len(current), "errors": errors,
              "changed": detect(baseline, current)}
    out = Path(a.out) if a.out else ROOT / "data/v2/change_log" / f"{today}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"date": today, "checked": report["checked"], "changed": len(report["changed"]),
                      "errors": len(errors), "out": str(out)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
