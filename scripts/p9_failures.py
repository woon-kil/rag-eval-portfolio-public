"""P9 검색 실패 분류 + 사람 확인 30건(성공 기준 '사람 표본 30건과 80% 이상 일치').

    PYTHONPATH=src .venv/bin/python scripts/p9_failures.py classify [results/<run>_dev]   # → plan/evidence/P9_failures.json
    PYTHONPATH=src .venv/bin/python scripts/p9_failures.py review                          # 사람 확인 화면(커밋 안 함)
    PYTHONPATH=src .venv/bin/python scripts/p9_failures.py score <내려받은 p9_failure_check_<TAG>.json>

규칙은 src/ragkit/failcls.py(사람 확인 전 고정). 입력은 감시 기준선과 같은 E5-org dev 결과.
표본: 1위가 정답이 아닌 문항 전부(30건 이하면 성공 문항을 무작위로 더해 30건). 사람은 자동 분류를 보지 않고(눈가림)
유형을 고른다. 일치율 = 사람 유형 == 자동 유형. '실패 아님'(1위 청크에도 답이 있음)은 불일치로 센다.
증거 파일에는 문항 id·유형·순위·문서 id만 남기고 원문은 남기지 않는다. 확인 화면은 data/v2/work/(무시 폴더)에 만든다.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragkit.config import load_config  # noqa: E402
from ragkit.failcls import CATS, classify as classify_row, item_meta, version_map  # noqa: E402
from ragkit.runner import corpus_org_map  # noqa: E402

CONFIG = ROOT / "configs" / "exp_v2f_e5_org.yaml"
DEFAULT_RUN = "results/665d5ffb4821_dev"      # 2026-12-05 03:37 무인 감시 결과(기준선과 113문항 순위 동일)
OUT = ROOT / "plan" / "evidence" / "P9_failures.json"
WORK = ROOT / "data" / "v2" / "work" / "failure_check_p9"
SEED = "p9-failure-check-v1"
N_CHECK = 30
HUMAN_EXTRA = {"NF": "실패 아님: 1위 청크에도 질문의 답이 있음"}


def jl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.open(encoding="utf-8") if l.strip()]


def context():
    cfg = load_config(CONFIG)
    items = {x["q_id"]: x for x in jl(ROOT / cfg["evalset"]["path"])}
    org_of = corpus_org_map(cfg, ROOT)
    titles = {}
    for m in cfg["corpus"].get("manifests", []):
        for r in csv.DictReader((ROOT / m).open(encoding="utf-8-sig")):
            titles.setdefault(r["doc_id"], r.get("title", ""))
    return cfg, items, org_of, titles, version_map(ROOT / "data" / "v2" / "version_table.csv")


def classify(run: str = DEFAULT_RUN) -> dict:
    _, items, org_of, _, versions = context()
    rows = []
    for r in jl(ROOT / run / "retrieval.jsonl"):
        it = items[r["q_id"]]
        top1 = (r.get("top5_doc_ids") or [None])[0]
        rows.append({"q_id": r["q_id"], "qtype": r["qtype"], "rank": r["rank"], "cat": classify_row(r, it, org_of, versions),
                     "gold_doc": it["doc_id"], "top1_doc": top1, "group": r.get("group")})
    res = {"run": run, "rules": "src/ragkit/failcls.py (2026-12-05 고정)", "n": len(rows),
           "counts": dict(collections.Counter(x["cat"] for x in rows)),
           "by_qtype": {t: dict(collections.Counter(x["cat"] for x in rows if x["qtype"] == t))
                        for t in sorted({x["qtype"] for x in rows})},
           "rows": rows}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("n", "counts", "by_qtype")}, ensure_ascii=False))
    return res


def sample(res: dict) -> list[str]:
    fails = sorted(r["q_id"] for r in res["rows"] if r["cat"] != "OK")
    oks = sorted(r["q_id"] for r in res["rows"] if r["cat"] == "OK")
    random.Random(SEED).shuffle(oks)
    return fails[:N_CHECK] + sorted(oks[:max(0, N_CHECK - len(fails))])


def chunk_texts(cfg: dict, ids: set[str]) -> dict[str, str]:
    idx = json.loads((ROOT / DEFAULT_RUN / "summary.json").read_text(encoding="utf-8")).get("index_hash")
    out = {}
    for c in jl(ROOT / "data" / "index" / idx / "chunks.jsonl"):
        if c["chunk_id"] in ids:
            out[c["chunk_id"]] = c["text"]
    return out


TEMPLATE = Path(__file__).with_name("p9_failures_review.html")


def review() -> Path:
    res = json.loads(OUT.read_text(encoding="utf-8"))
    cfg, items, org_of, titles, _ = context()
    run_rows = {r["q_id"]: r for r in jl(ROOT / res["run"] / "retrieval.jsonl")}
    qs = sample(res)
    top1_ids = {run_rows[q]["top_chunk_ids"][0] for q in qs}
    texts = chunk_texts(cfg, top1_ids)
    by = {r["q_id"]: r for r in res["rows"]}
    view = []
    for q in qs:
        it, rr = items[q], run_rows[q]
        m = item_meta(it)
        doc = lambda d: f"{org_of.get(d, '?')} · {titles.get(d, d)}"
        view.append({"q": q, "qtype": it["qtype"], "question": it["question"], "answer": it.get("answer", ""),
                     "evidence": it.get("evidence", ""), "gold_doc": doc(it["doc_id"]), "rank": rr["rank"],
                     "top1_doc": doc(by[q]["top1_doc"]), "top1_text": texts.get(rr["top_chunk_ids"][0], ""),
                     "top5": [doc(d) for d in rr.get("top5_doc_ids", [])],
                     "src_doc": doc(m["src_doc"]) if it["qtype"] == "twohop" and m.get("src_doc") else "",
                     # I-090: 문서가 같은지는 사람이 이름을 눈으로 대조하지 않게 문서 ID로 알려 준다(판정은 사람 몫)
                     "same_gold": by[q]["top1_doc"] == it["doc_id"],
                     "same_src": bool(m.get("src_doc")) and by[q]["top1_doc"] == m.get("src_doc")})
    tag = hashlib.sha256((SEED + json.dumps(qs)).encode()).hexdigest()[:12]
    random.Random(tag + ":order").shuffle(view)
    WORK.mkdir(parents=True, exist_ok=True)
    cats = {**CATS, **HUMAN_EXTRA}
    html = (TEMPLATE.read_text(encoding="utf-8")
            .replace("__ITEMS__", json.dumps(view, ensure_ascii=False).replace("</", "<\\/"))
            .replace("__TAG__", tag).replace("__CATS__", json.dumps(cats, ensure_ascii=False)))
    out = WORK / "review.html"
    out.write_text(html, encoding="utf-8")
    print(out, len(view), "tag", tag)
    return out


def score(human: Path) -> dict:
    res = json.loads(OUT.read_text(encoding="utf-8"))
    by = {r["q_id"]: r["cat"] for r in res["rows"]}
    h = json.loads(human.read_text(encoding="utf-8"))["results"]
    done = {q: x["cat"] for q, x in h.items() if x.get("cat")}
    agree = sum(done[q] == by[q] for q in done)
    out = {"n": len(done), "agree": agree, "rate": round(agree / len(done), 4) if done else None,
           "pass_80": bool(done) and len(done) >= N_CHECK and agree / len(done) >= 0.8,
           "auto_counts": dict(collections.Counter(by[q] for q in done)),
           "human_counts": dict(collections.Counter(done.values())),
           "confusion": dict(collections.Counter(f"{by[q]}→{done[q]}" for q in done if by[q] != done[q])),
           "changed": [{"q_id": q, "auto": by[q], "human": done[q], "memo": h[q].get("memo", "")}
                       for q in sorted(done) if by[q] != done[q]]}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["classify", "review", "score"])
    ap.add_argument("args", nargs="*")
    a = ap.parse_args()
    if a.cmd == "classify":
        classify(*(a.args[:1] or [DEFAULT_RUN]))
    elif a.cmd == "review":
        review()
    else:
        score(Path(a.args[0]))
