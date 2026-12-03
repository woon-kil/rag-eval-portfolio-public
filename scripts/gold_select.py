"""정답 Markdown 30쪽 선정(P1, R-032).

결과를 보기 전에 규칙을 고정한다: 고정 시드, 기관당 1문서, 형식별 쪽 목표, 문서당 최대 2쪽.
문서는 시드 순서대로 쪽 목표를 채울 때까지 쓴다. HWP·HWPX는 사람이 PDF로 저장해야 하므로
예비 1건씩 포함해 미리 정한 수만 인쇄 목록에 넣고, PDF(별표, 대개 1쪽)는 후보 전체를 시드 순서로 둔다.
쪽 후보는 '표 선이 있는 쪽'(가로·세로 선분 수)으로 고르며 평가 대상 파서의 표 탐지 결과는 쓰지 않는다.

    python scripts/gold_select.py docs     # 문서 선정 + 인쇄할 HWP·HWPX 복사
    python scripts/gold_select.py pages    # 쪽 선정(+ 쪽 이미지 생성). HWP·HWPX는 PDF 저장 후 실행
"""
from __future__ import annotations

import csv
import json
import random
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data/raw/lawgo/files"
GOLD = ROOT / "data/gold"
SEL = GOLD / "selection.json"
SEED = 20261126
PAGE_TARGET = {"hwp": 16, "hwpx": 6, "pdf": 8}  # 합계 30
N_DOCS = {"hwp": 9, "hwpx": 4, "pdf": 99}  # HWP·HWPX는 목표/2 + 예비 1
PAGES_PER_DOC = 2
MIN_RULES = 8  # 표로 볼 최소 선분 수(가로+세로)


def candidates() -> list[dict]:
    tables = json.loads((ROOT / "data/raw/lawgo/tables.json").read_text(encoding="utf-8"))
    rows = csv.DictReader(open(ROOT / "data/manifests/lawgo.csv", encoding="utf-8"))
    return sorted((r for r in rows if not r["dup_of"] and not r["exclude"]
                   and tables.get(r["doc_id"], {}).get("tables_2x2", 0) >= 1), key=lambda r: r["doc_id"])


def pick_docs(rows: list[dict], seed: int = SEED, n_docs: dict = N_DOCS) -> list[dict]:
    rng = random.Random(seed)
    used_orgs: set[str] = set()
    out = []
    for ext in ("hwp", "hwpx", "pdf"):
        pool = [r for r in rows if r["ext"] == ext]
        rng.shuffle(pool)
        got = 0
        for r in pool:
            if got == n_docs[ext]:
                break
            if r["org"] in used_orgs:
                continue
            used_orgs.add(r["org"])
            out.append({"doc_id": r["doc_id"], "ext": ext, "org": r["org"], "title": r["title"]})
            got += 1
    return out


def ruled_pages(pdf: Path) -> list[int]:
    import pymupdf
    pages = []
    with pymupdf.open(pdf) as doc:
        for i, page in enumerate(doc):
            n = 0
            for d in page.get_drawings():
                for it in d["items"]:
                    if it[0] == "l":
                        a, b = it[1], it[2]
                        n += abs(a.x - b.x) < 1 or abs(a.y - b.y) < 1
                    elif it[0] == "re":
                        n += 4
            if n >= MIN_RULES:
                pages.append(i + 1)
    return pages


def pick_pages(cands: list[int], doc_id: str, seed: int = SEED, k: int = PAGES_PER_DOC) -> list[int]:
    rng = random.Random(f"{seed}:{doc_id}")
    return sorted(rng.sample(cands, min(k, len(cands))))


def page_pdf(d: dict) -> Path:
    return RAW / f"{d['doc_id']}.pdf" if d["ext"] == "pdf" else GOLD / "printed" / f"{d['doc_id']}.pdf"


def cmd_docs() -> None:
    docs = pick_docs(candidates())
    GOLD.mkdir(parents=True, exist_ok=True)
    out = GOLD / "to_print"
    out.mkdir(exist_ok=True)
    (GOLD / "printed").mkdir(exist_ok=True)
    for i, d in enumerate(docs, 1):
        d["no"] = i
        if d["ext"] != "pdf":
            shutil.copy2(RAW / f"{d['doc_id']}.{d['ext']}", out / f"{d['doc_id']}.{d['ext']}")
    SEL.write_text(json.dumps({"seed": SEED, "page_target": PAGE_TARGET, "n_docs": N_DOCS, "pages_per_doc": PAGES_PER_DOC,
                               "min_rules": MIN_RULES, "docs": docs}, ensure_ascii=False, indent=1) + "\n",
                   encoding="utf-8")
    for d in docs:
        print(d["no"], d["ext"], d["org"], d["title"], d["doc_id"])


def cmd_pages() -> None:
    import pymupdf
    sel = json.loads(SEL.read_text(encoding="utf-8"))
    missing = [d["doc_id"] for d in sel["docs"] if not page_pdf(d).exists()]
    if missing and len(missing) < sum(d["ext"] != "pdf" for d in sel["docs"]):
        print("주의: 예비 문서 PDF가 없어도 목표를 채우면 진행한다")
        sel["docs"] = [d for d in sel["docs"] if d["doc_id"] not in missing]
        missing = []
    if missing:
        sys.exit("PDF 저장이 아직 없는 문서: " + ", ".join(missing))
    img = GOLD / "pages"
    img.mkdir(exist_ok=True)
    left = dict(sel["page_target"])
    for d in sel["docs"]:
        cands = ruled_pages(page_pdf(d))
        d["candidate_pages"] = cands
        d["pages"] = pick_pages(cands, d["doc_id"], sel["seed"], min(sel["pages_per_doc"], left[d["ext"]]))
        left[d["ext"]] -= len(d["pages"])
        with pymupdf.open(page_pdf(d)) as doc:
            for p in d["pages"]:
                doc[p - 1].get_pixmap(dpi=150).save(img / f"{d['doc_id']}_p{p}.png")
        print(d["no"], d["ext"], d["doc_id"], "후보", len(cands), "선정", d["pages"])
    SEL.write_text(json.dumps(sel, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print("쪽 합계", sum(len(d["pages"]) for d in sel["docs"]), "부족", {k: v for k, v in left.items() if v})


if __name__ == "__main__":
    {"docs": cmd_docs, "pages": cmd_pages}[sys.argv[1]]()
