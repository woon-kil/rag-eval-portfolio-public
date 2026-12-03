"""v2 새 문서 표 추출 점검(P6, I-081, P-010 '사람 확인 20표', R-145).

결과를 보기 전에 규칙을 고정한다(plan/evidence/P6_table_check_protocol.md):
- 모집단: corpus_v2d 문서 중 v1(corpus_p2)에 없던 새 문서, 색인 d70c958fb8da의 GFM 표.
  '<표>' 자리표시로 표를 잃은 관대한 파서 문서는 손실이 이미 확인돼 모집단에서 뺀다.
- 표 단위: 같은 문서에서 첫 줄(머리 행)이 같은 GFM 블록은 같은 표로 본다. 머리+구분+데이터 2행 이상만.
- 문서: 고정 시드로 HWP(hwp5html) 8개, HWPX(hwpx-stdlib) 2개. 기관당 1문서. 표 2개 이상인 문서만.
- 표: 문서당 2개. 별표 구역(청크 머리에 '별표') 표가 있으면 1개는 거기서, 나머지는 남은 표 중에서 무작위.
- 원문: 사람이 한컴 뷰어로 PDF 저장 → 쪽은 표 첫 데이터 행 글자로 찾는다(파서 출력은 위치 찾기에만 씀).

    python scripts/v2_table_check.py select   # 표본 고정 + 인쇄할 원본 복사(data/v2/work/tablecheck/print/)
    python scripts/v2_table_check.py pages    # PDF 저장 뒤: 표 쪽 찾기 + 쪽 이미지 + 자동 숫자 대조
    python scripts/v2_table_check.py build    # 확인 화면 생성
    python scripts/v2_table_check.py score <answers.json>  # 사람 표시 집계(문제 표 수와 판정)
"""
from __future__ import annotations

import json
import random
import re
import shutil
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "data/index/d70c958fb8da/chunks.jsonl"
MANIFEST = ROOT / "data/index/d70c958fb8da/manifest.json"
RAW = ROOT / "data/raw/lawgo/files"
WORK = ROOT / "data/v2/work/tablecheck"   # gitignored(원문 파생물)
SEL = WORK / "selection.json"
SEED = 20261201
N_DOCS = {"hwp5html": 8, "hwpx-stdlib": 2}
PER_DOC = 2
ITEMS = ["행 이름", "숫자", "기호", "칸 배치"]
RULE = {"ok_max": 2, "separate_max": 5}  # 문제 표 ≤2 v1 수준, 3~5 따로 집계, ≥6 파서 개선 결정


def ids(name: str) -> list[str]:
    p = ROOT / "data/manifests" / name
    return [l.strip() for l in p.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]


def orgs() -> dict[str, str]:
    import csv
    out = {}
    for f in sorted((ROOT / "data/manifests").glob("lawgo*.csv")):
        for r in csv.DictReader(open(f, encoding="utf-8-sig")):
            out.setdefault(r["doc_id"], r["org"])
    return out


def tables() -> dict[str, list[dict]]:
    """새 문서의 표: doc_id -> [{key, block, in_annex, chunk_id}] (첫 등장 순)."""
    v1 = set(ids("corpus_p2.txt"))
    new = [d for d in ids("corpus_v2d.txt") if d not in v1]
    out: dict[str, list[dict]] = defaultdict(list)
    seen: dict[str, set] = defaultdict(set)
    for line in open(INDEX, encoding="utf-8"):
        x = json.loads(line)
        d = x["doc_id"]
        if d not in new:
            continue
        head = x["text"].split("\n", 1)[0]
        for blk in re.findall(r"(?:^\|.*\|\n?)+", x["text"], re.M):
            ls = blk.strip().split("\n")
            if len(ls) < 4 or ls[0] in seen[d]:
                continue
            seen[d].add(ls[0])
            out[d].append({"key": ls[0], "block": blk.strip(), "in_annex": "별표" in head, "chunk_id": x["chunk_id"]})
    return out


def select() -> dict:
    man = json.loads(MANIFEST.read_text(encoding="utf-8"))
    parser = {p["doc_id"]: p["parser"] for p in man["per_doc"]}
    org = orgs()
    tabs = tables()
    rng = random.Random(SEED)
    docs, used = [], set()
    for p, n in N_DOCS.items():
        cand = sorted(d for d, t in tabs.items() if parser.get(d) == p and len(t) >= PER_DOC)
        rng.shuffle(cand)
        k = 0
        for d in cand:
            if k == n:
                break
            if org.get(d) in used:
                continue
            used.add(org.get(d))
            docs.append(d)
            k += 1
    items = []
    for d in docs:
        t = tabs[d]
        annex = [i for i, x in enumerate(t) if x["in_annex"]]
        pick = [rng.choice(annex)] if annex else []
        rest = [i for i in range(len(t)) if i not in pick]
        pick += rng.sample(rest, PER_DOC - len(pick))
        for i in pick:
            items.append({"tid": f"T{len(items) + 1:02d}", "doc_id": d, "org": org.get(d, ""), "parser": parser[d],
                          "n_tables_in_doc": len(t), "table_idx": i, **t[i]})
    sel = {"seed": SEED, "rule": RULE, "items_checked": ITEMS, "docs": docs, "items": items}
    WORK.mkdir(parents=True, exist_ok=True)
    SEL.write_text(json.dumps(sel, ensure_ascii=False, indent=1), encoding="utf-8")
    pr = WORK / "print"
    pr.mkdir(exist_ok=True)
    (WORK / "printed").mkdir(exist_ok=True)
    for d in docs:
        src = next(RAW.glob(d + ".*"))
        shutil.copy2(src, pr / src.name)
    return sel


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s)


def cells(block: str) -> list[list[str]]:
    rows = []
    for l in block.split("\n"):
        if re.fullmatch(r"\|(\s*---\s*\|)+", l.strip()):
            continue
        rows.append([c.strip() for c in re.split(r"(?<!\\)\|", l.strip().strip("|"))])
    return rows


NUM = re.compile(r"\d[\d,.]*")


def locate(pages: list[str], block: str) -> list[int]:
    """표가 걸친 쪽 번호(0부터). 칸 글자(공백 제거, 2자 이상)가 가장 많이 맞는 쪽을 중심으로,
    마지막 행의 칸이 다음 쪽에 있으면 이어 붙인다(최대 3쪽)."""
    rs = cells(block)
    allc = [norm(c) for r in rs for c in r if len(norm(c)) >= 2]
    np_ = [norm(p) for p in pages]
    score = [sum(c[:20] in p for c in allc) for p in np_]
    if not allc or max(score) == 0:
        return []
    best = max(range(len(pages)), key=lambda i: score[i])
    first = [norm(c)[:20] for c in rs[1] if len(norm(c)) >= 2] if len(rs) > 1 else []
    start = best
    if first and not any(c in np_[best] for c in first) and best > 0 and any(c in np_[best - 1] for c in first):
        start = best - 1
    out = [start] if start == best else [start, best]
    last = [norm(c)[:20] for c in rs[-1] if len(norm(c)) >= 2]
    while last and len(out) < 3 and not any(c in np_[out[-1]] for c in last) and out[-1] + 1 < len(pages) \
            and any(c in np_[out[-1] + 1] for c in last):
        out.append(out[-1] + 1)
    return out


def table_rects(page, want: list[str], vertical: bool = False) -> list:
    """표 칸 글자가 든 글 덩어리(block) 위치. 같은 낱말이 쪽 여러 곳에 있을 수 있어,
    칸이 가장 많이 모인 구간(쪽 높이의 60%, 가로형은 너비의 60%)만 고른다. 공백은 무시하고 비교."""
    import pymupdf
    cs = [norm(c)[:12] for c in want if len(norm(c)) >= 2]
    hits = []  # (pos, rect, set of cells)
    for b in page.get_text("blocks"):
        t = norm(b[4])
        if not t:
            continue
        m = {c for c in cs if c in t or (len(t) >= 2 and t in c)}
        if m:
            r = pymupdf.Rect(b[:4])
            hits.append((r.x0 if vertical else r.y0, r, m))
    if not hits:
        return []
    span = (page.rect.width if vertical else page.rect.height) * 0.6
    best = max(((len(set().union(*[h[2] for h in hits if a <= h[0] <= a + span])), a) for a, _, _ in hits))
    a = best[1]
    return [h[1] for h in hits if a <= h[0] <= a + span]


def turn(page) -> int:
    """쪽 글자 방향의 다수결로 돌릴 각도(0, 90, 270). 글자가 위→아래로 놓였으면 가로형 쪽."""
    from collections import Counter
    c = Counter()
    for b in page.get_text("dict")["blocks"]:
        for l in b.get("lines", []):
            c[tuple(round(v) for v in l["dir"])] += sum(len(sp["text"]) for sp in l["spans"])
    d = c.most_common(1)[0][0] if c else (1, 0)
    return {(0, 1): 270, (0, -1): 90}.get(d, 0)


def pages_cmd() -> dict:
    import pymupdf
    sel = json.loads(SEL.read_text(encoding="utf-8"))
    img = WORK / "img"
    img.mkdir(exist_ok=True)
    out = []
    for it in sel["items"]:
        pdf = pymupdf.open(WORK / "printed" / f"{it['doc_id']}.pdf")
        texts = [p.get_text() for p in pdf]
        pg = locate(texts, it["block"])
        files, crops = [], []
        want = [c for r in cells(it["block"]) for c in r if len(norm(c)) >= 2]
        for i in pg:
            page = pdf[i]
            # 가로형 쪽(글자가 세로로 놓인 쪽)은 글자가 바로 읽히게 돌려서 그린다.
            ang = turn(page)
            f = img / f"{it['tid']}_p{i + 1}.jpg"
            page.get_pixmap(matrix=pymupdf.Matrix(110 / 72, 110 / 72).prerotate(ang)).save(f, jpg_quality=72)
            files.append(f.name)
            # 표 부분만 자른 그림(휴대폰에서 읽기 쉽게). 칸 글자 위치가 2개 이상 잡힐 때만, 아니면 쪽 전체.
            rects = table_rects(page, want, vertical=bool(ang))
            if len(rects) >= 2:
                if ang:   # 돌린 쪽은 표가 가로(x) 방향으로 이어지므로 x 범위로 자른다
                    x0 = max(0, min(r.x0 for r in rects) - 36)
                    x1 = min(page.rect.x1, max(r.x1 for r in rects) + 36)
                    clip = pymupdf.Rect(x0, page.rect.y0, x1, page.rect.y1)
                else:
                    y0 = max(0, min(r.y0 for r in rects) - 36)
                    y1 = min(page.rect.y1, max(r.y1 for r in rects) + 36)
                    clip = pymupdf.Rect(page.rect.x0, y0, page.rect.x1, y1)
                g = img / f"{it['tid']}_p{i + 1}_crop.jpg"
                page.get_pixmap(matrix=pymupdf.Matrix(170 / 72, 170 / 72).prerotate(ang), clip=clip).save(g, jpg_quality=75)
                crops.append(g.name)
            else:
                crops.append(f.name)
        nums = NUM.findall("\n".join(l for l in it["block"].split("\n")))
        pool = "\n".join(texts[i] for i in pg) if pg else ""
        hit = sum(n in pool for n in nums)
        out.append({"tid": it["tid"], "pages": [i + 1 for i in pg], "images": files, "crops": crops,
                    "auto_numbers": {"total": len(nums), "found_on_pages": hit}})
    (WORK / "pages.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"items": out}


# --- P-011(사람 결정 2026-12-01 '따로 집계'): 그림형 표 표시 규칙 -------------------------------
# 평가셋 v2 고정 때 문항마다 evidence_kind 를 붙인다: 'diagram_table'(그림형 표) / 'table' / 'text'.
# 그림형 표 = 근거 줄이 든 GFM 표 조각의 열이 12개 이상이고 빈칸이 85% 넘는 것(표 점검 때 쓴 규칙 그대로).
DIAGRAM_MIN_COLS = 12
DIAGRAM_EMPTY = 0.85


def is_diagram_block(block: str) -> bool:
    rs = cells(block)
    c = [x for r in rs for x in r]
    return bool(c) and max(len(r) for r in rs) >= DIAGRAM_MIN_COLS and sum(1 for x in c if not x.strip()) / len(c) > DIAGRAM_EMPTY


def evidence_kind(texts: list[str], line: str) -> str:
    """texts: 그 문서의 청크 본문들, line: 근거 줄(원문 그대로). 근거 줄이 든 표 조각으로 판정."""
    key = line.strip()
    if not key.startswith("|"):
        return "text"
    for t in texts:
        for blk in re.findall(r"(?:^\|.*\|\n?)+", t, re.M):
            if key in blk:
                return "diagram_table" if is_diagram_block(blk) else "table"
    return "table"


TEMPLATE = ROOT / "scripts/tablecheck_template.html"


def titles() -> dict[str, str]:
    import csv
    out = {}
    for f in sorted((ROOT / "data/manifests").glob("lawgo*.csv")):
        for r in csv.DictReader(open(f, encoding="utf-8-sig")):
            out.setdefault(r["doc_id"], r["title"])
    return out


def build() -> Path:
    """확인 화면. 자동 숫자 대조·파서 이름은 넣지 않는다(사람 화면에 자동 판정 숨김)."""
    import base64
    sel = json.loads(SEL.read_text(encoding="utf-8"))
    pg = {x["tid"]: x for x in json.loads((WORK / "pages.json").read_text(encoding="utf-8"))}
    tt = titles()
    b64 = lambda n: "data:image/jpeg;base64," + base64.b64encode((WORK / "img" / n).read_bytes()).decode()
    items = []
    for it in sel["items"]:
        p = pg[it["tid"]]
        items.append({"tid": it["tid"], "org": it["org"], "title": tt.get(it["doc_id"], ""), "annex": it["in_annex"],
                      "pages": p["pages"], "rows": cells(it["block"]),
                      "crop": [b64(n) for n in p["crops"]], "full": [b64(n) for n in p["images"]]})
    data = {"items": items, "checks": ITEMS}
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*DATA*/", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    out = WORK / "index.html"
    out.write_text(html, encoding="utf-8")
    return out


def score(answers: dict) -> dict:
    """규칙(P6_table_check_protocol.md): 틀림 하나라도 → 문제 표, 틀림 없고 판단 불가 있음 → 분모 제외, 넷 다 맞음 → 정상.
    문제 비율 ≤10% v1 수준 / ≤25% 표 근거 문항 따로 집계 / 그 위 파서 개선 결정."""
    prob, excl, ok = [], [], []
    for tid, a in sorted(answers.items()):
        v = [a["marks"].get(c) for c in ITEMS]
        if None in v:
            raise SystemExit(f"{tid}: 표시가 덜 됨 {a['marks']}")
        (prob if "틀림" in v else excl if "판단 불가" in v else ok).append(tid)
    n = len(prob) + len(ok)
    r = len(prob) / n if n else 0.0
    verdict = "v1 수준" if r <= 0.10 + 1e-9 else "표 근거 문항 따로 집계" if r <= 0.25 + 1e-9 else "파서 개선 결정 필요"
    by_item = {c: sum(1 for a in answers.values() if a["marks"][c] == "틀림") for c in ITEMS}
    return {"n_marked": len(answers), "denominator": n, "problem": prob, "excluded": excl, "ok": ok,
            "problem_rate": round(r, 3), "verdict": verdict, "wrong_by_item": by_item}


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "score":
        ans = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))["answers"]
        print(json.dumps(score(ans), ensure_ascii=False, indent=1))
        return 0
    if cmd == "build":
        o = build()
        print(o.relative_to(ROOT), f"{o.stat().st_size / 1e6:.2f} MB")
        return 0
    if cmd == "pages":
        r = pages_cmd()["items"]
        for x in r:
            print(x["tid"], "쪽", x["pages"], "숫자", f"{x['auto_numbers']['found_on_pages']}/{x['auto_numbers']['total']}")
        print("쪽 못 찾음:", [x["tid"] for x in r if not x["pages"]])
        return 0
    if cmd == "select":
        s = select()
        print(f"문서 {len(s['docs'])}개, 표 {len(s['items'])}개 → {SEL.relative_to(ROOT)}")
        for d in s["docs"]:
            print(" ", d)
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
