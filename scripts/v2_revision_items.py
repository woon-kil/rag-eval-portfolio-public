# P5 개정 후보 확인 화면용 항목 만들기: 직전↔현재 대조 결과(P5_revision_probe/main.json)에서
# 금액·기간 숫자가 바뀐 조문을 골라, 두 판의 조문 본문을 나란히 둔다.
# 제외 규칙(사람 확인 전 고정): 공통 조문의 90% 넘게 바뀐 규정은 조문 번호가 재편된 것으로 보고 뺀다.
# 원문이 든 전체본은 data/v2/work/, 커밋본은 원문 필드를 뺀다(I-073).
# 실행: PYTHONPATH=src .venv/bin/python scripts/v2_revision_items.py --config configs/exp_v2d_e4.yaml
import argparse
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from ragkit.config import load_config  # noqa: E402
from ragkit.parsers import build_adapters  # noqa: E402
import v2_revision_probe as R  # noqa: E402

RESTRUCTURE = 0.9


def readable_articles(text: str) -> dict[str, str]:
    """조문 번호(공백 제거) → 사람이 읽을 본문(공백 유지, 1500자까지)."""
    out, ms = {}, list(R.ART.finditer(text))
    for k, m in enumerate(ms):
        key = R.norm(m.group(1))
        end = ms[k + 1].start() if k + 1 < len(ms) else len(text)
        body = re.sub(r"\s+", " ", text[m.start():end]).strip()
        out.setdefault(key, body[:1500] + ("…" if len(body) > 1500 else ""))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", default="plan/evidence/P5_revision_items.json")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    adapters = build_adapters(cfg["parser"]["chain"])
    corpus = {l.strip() for l in (ROOT / cfg["corpus"]["docs"]).open(encoding="utf-8") if l.strip() and not l.startswith("#")}
    man = {}
    for f in ("lawgo.csv", "lawgo_v2.csv", "lawgo_v2b.csv", "lawgo_prev_probe.csv", "lawgo_prev_main.csv"):
        for r in csv.DictReader((ROOT / "data/manifests" / f).open(encoding="utf-8")):
            man.setdefault(r["page_url"].split("=")[-1], []).append(r)

    def prev_body(rs):
        rs = [r for r in rs if not re.search(r"신구|개정이유", r["file_name"])]
        return [r for r in rs if "일부개정" not in r["file_name"]] or rs

    items, skipped = [], []
    for src in ("plan/evidence/P5_revision_probe.json", "plan/evidence/P5_revision_main.json"):
        for row in json.loads((ROOT / src).read_text(encoding="utf-8"))["rows"]:
            if "error" in row or not row["qty_changed"]:
                continue
            if row["changed"] / max(1, row["common"]) > RESTRUCTURE:
                skipped.append({"title": row["title"], "reason": f"조문 재편({row['changed']}/{row['common']})", "n": len(row["qty_changed"])})
                continue
            cur = "\n".join(R.text_of(ROOT / "data/raw/lawgo/files" / f"{r['doc_id']}.{r['ext']}", r["doc_id"], adapters)
                            for r in man[row["seq"]] if r["doc_id"] in corpus)
            prev = "\n".join(R.text_of(ROOT / "data/raw/lawgo/prev" / f"{r['doc_id']}.{r['ext']}", r["doc_id"], adapters)
                             for r in prev_body(man[row["prev_seq"]]))
            pa, ca = readable_articles(prev), readable_articles(cur)
            na, nc = R.articles(prev), R.articles(cur)   # 숫자 차이는 자르지 않은 전체 조문으로 계산
            for art in row["qty_changed"]:
                qa, qb = R.qty(na.get(art, "")), R.qty(nc.get(art, ""))
                items.append({"org": re.sub(r"^\d+\.\s*\(([^)]*)\).*", r"\1", row["title"]),
                              "reg": re.sub(r"^\d+\.\s*\([^)]*\)\s*", "", row["title"]).split(" [")[0],
                              "article": art, "prev_eff": row["prev_eff"], "cur_eff": row["cur_eff"],
                              "only_prev": [f"{n}{u}" for (n, u) in (qa - qb)], "only_cur": [f"{n}{u}" for (n, u) in (qb - qa)],
                              "prev_text": pa.get(art, ""), "cur_text": ca.get(art, "")})
    for i, x in enumerate(items, 1):
        x["id"] = f"R{i:03d}"
    obj = {"rule": f"공통 조문 {int(RESTRUCTURE*100)}% 초과 변경 규정 제외", "n": len(items),
           "regs": len({(x['org'], x['reg']) for x in items}), "skipped": skipped, "items": items}
    full = ROOT / "data/v2/work" / Path(a.out).name
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    pub = {**obj, "items": [{k: v for k, v in x.items() if k not in ("prev_text", "cur_text", "context")} for x in items]}
    (ROOT / a.out).write_text(json.dumps(pub, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"items": len(items), "regs": obj["regs"], "skipped": skipped}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
