# P5 개정 추적 원천 점검(P-003): 무작위 10개 규정의 직전 판과 현재 판을 조문 단위로 맞대어
# 금액·기간 숫자(원·일·개월·년·시간·% 등)가 바뀐 조문을 센다. 커밋용 출력에는 원문을 넣지 않는다(I-073).
# 실행: PYTHONPATH=src .venv/bin/python scripts/v2_revision_probe.py --config configs/exp_v2b_e4.yaml
import argparse
import collections
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragkit.config import load_config  # noqa: E402
from ragkit.parsers import build_adapters, parse_with_fallback  # noqa: E402

ART = re.compile(r"(?m)(?:^|\s)(제\s*\d+\s*조(?:\s*의\s*\d+)?)\s*[\(（]")
QTY = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(만원|천원|원|개월|일|월|년|시간|분|%|퍼센트|호봉|배)")


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s)


def articles(text: str) -> dict[str, str]:
    """조문 번호 → 본문(공백 제거). 같은 번호가 여러 번 나오면(부칙 등) 처음 것만."""
    out, ms = {}, list(ART.finditer(text))
    for k, m in enumerate(ms):
        key = norm(m.group(1))
        end = ms[k + 1].start() if k + 1 < len(ms) else len(text)
        out.setdefault(key, norm(text[m.start():end]))
    return out


DATE = re.compile(r"\d{4}\s*[.년]\s*\d{1,2}\s*[.월]\s*\d{1,2}\s*[.일]?|\d{4}년|\d{2,4}\.\s*\d{1,2}\.")


def qty(s: str) -> collections.Counter:
    """금액·기간 숫자. 날짜(개정일·시행일 표기)는 빼고 센다(점검에서 날짜만 바뀐 조문이 오탐으로 나옴)."""
    return collections.Counter((a.replace(",", ""), u) for a, u in QTY.findall(DATE.sub(" ", s)))


def compare(prev: str, cur: str) -> dict:
    a, b = articles(prev), articles(cur)
    common = sorted(set(a) & set(b))
    changed = [k for k in common if a[k] != b[k]]
    qty_changed = [k for k in changed if qty(a[k]) != qty(b[k])]
    return {"articles_prev": len(a), "articles_cur": len(b), "common": len(common),
            "changed": len(changed), "qty_changed": qty_changed}


def text_of(path: Path, doc_id: str, adapters) -> str:
    res = parse_with_fallback(path, doc_id, adapters)
    return res.document.to_markdown() if res.document else ""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--probe", default="/tmp/p5/rev_probe.json")
    ap.add_argument("--out", default="plan/evidence/P5_revision_probe.json")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    adapters = build_adapters(cfg["parser"]["chain"])
    man = {}
    for f in ("lawgo.csv", "lawgo_v2.csv", "lawgo_v2b.csv", "lawgo_prev_probe.csv", "lawgo_prev_main.csv"):
        if not (ROOT / "data/manifests" / f).exists():
            continue
        for r in csv.DictReader((ROOT / "data/manifests" / f).open(encoding="utf-8")):
            man.setdefault(r["page_url"].split("=")[-1], []).append(r)
    corpus = {l.strip() for l in (ROOT / cfg["corpus"]["docs"]).open(encoding="utf-8") if l.strip() and not l.startswith("#")}
    # 현재 판 = 코퍼스에 든 문서만(개정문·신구대조표는 코퍼스에서 빠져 있음, I-077·I-078). 직전 판 = 개정문·신구대조·개정이유를 뺀 본문
    cur_body = lambda rs: [r for r in rs if r["doc_id"] in corpus]
    def body(rs):
        """직전 판 본문: 신구대조·개정이유는 빼고, '일부개정' 이름 파일은 다른 본문 파일이 있을 때만 뺀다(이름만 일부개정인 전문도 있음)."""
        rs = [r for r in rs if not re.search(r"신구|개정이유", r["file_name"])]
        full = [r for r in rs if "일부개정" not in r["file_name"]]
        return full or rs
    rows = []
    for p in json.loads(Path(a.probe).read_text(encoding="utf-8")):
        cur_r, prev_r = cur_body(man.get(p["seq"], [])), body(man.get(p["prev_seq"], []))
        cur = "\n".join(text_of(ROOT / "data/raw/lawgo/files" / f"{r['doc_id']}.{r['ext']}", r["doc_id"], adapters) for r in cur_r)
        prev = "\n".join(text_of(ROOT / "data/raw/lawgo/prev" / f"{r['doc_id']}.{r['ext']}", r["doc_id"], adapters) for r in prev_r)
        res = compare(prev, cur) if prev and cur else {"error": "파싱 실패 또는 파일 없음"}
        rows.append({"seq": p["seq"], "prev_seq": p["prev_seq"], "title": p["title"], "cur_eff": p["cur_eff"],
                     "prev_eff": p["prev_eff"], "cur_files": len(cur_r), "prev_files": len(prev_r), **res})
        print(p["title"][:30], res if "error" in res else {k: (len(v) if isinstance(v, list) else v) for k, v in res.items()})
    ok = [r for r in rows if "error" not in r]
    summary = {"regs": len(rows), "parsed": len(ok), "qty_changed_articles": sum(len(r["qty_changed"]) for r in ok),
               "regs_with_qty_change": sum(1 for r in ok if r["qty_changed"])}
    Path(a.out).write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
