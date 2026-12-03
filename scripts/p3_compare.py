"""P3 실험 비교: 기준(E0) 대비 Δ와 짝지은 부트스트랩 CI, 출처·질문 유형별 분해, 청크 길이·머리글 교란 점검.

    .venv/bin/python scripts/p3_compare.py BASE_RUN RUN [RUN ...] [--strip-prefix RUN]

RUN = results/<run_hash>_dev 디렉터리 이름(예: cb4510b1dee0_dev). 색인 해시는 summary.json에서 읽는다.
--strip-prefix: 그 run의 상위 청크에서 머리글 첫 줄('[...]')을 지우고 다시 판정해 머리글이 판정을 부풀리는지 본다.
--flatten-evidence: 그 run(E1-ref처럼 표를 평탄화한 색인)은 근거 문장도 같은 방식으로 평탄화해 다시 판정한 값을
  함께 낸다. 표 근거는 '| a | b |' 형식이라 평탄화한 청크와는 글자 그대로 맞을 수 없기 때문(R-082: 이 값이 주값).
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragkit.evalset import load_evalset  # noqa: E402
from ragkit.chunking import flatten_tables  # noqa: E402
from ragkit.metrics import RetrievedChunk, first_hit_rank  # noqa: E402

B = 10000


def load_run(name: str) -> tuple[dict, dict]:
    d = ROOT / "results" / name
    summ = json.loads((d / "summary.json").read_text())
    rows = {r["q_id"]: r for r in map(json.loads, (d / "retrieval.jsonl").read_text().splitlines()) if r.get("q_id")}
    return summ, rows


def chunks(index_hash: str) -> dict:
    p = ROOT / "data" / "index" / index_hash / "chunks.jsonl"
    return {c["chunk_id"]: c for c in map(json.loads, p.read_text().splitlines())}


def mean(xs):
    return sum(xs) / len(xs) if xs else float("nan")


def paired(base: dict, run: dict, ids: list[str], key: str, seed: str) -> tuple[float, float, float]:
    d = [run[i][key] - base[i][key] for i in ids]
    rng = random.Random(seed)
    bs = sorted(mean([d[rng.randrange(len(d))] for _ in d]) for _ in range(B))
    return mean(d), bs[int(0.025 * B)], bs[int(0.975 * B) - 1]


def find(summ: dict, *names):
    for n in names:
        cur = summ
        for part in n.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        if cur:
            return cur
    raise KeyError(names)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--strip-prefix", default=None)
    ap.add_argument("--flatten-evidence", default=None)
    a = ap.parse_args()

    bsum, base = load_run(a.base)
    ev_path = find(bsum, "config.evalset.path", "evalset_path")
    items = {i.q_id: i for i in load_evalset(ROOT / ev_path, split="dev") if i.answerable}
    ids = sorted(i for i in items if i in base)
    groups = {"전체": ids}
    for i in ids:
        groups.setdefault(f"출처:{items[i].source}", []).append(i)
        groups.setdefault(f"유형:{items[i].qtype}", []).append(i)

    out = {"base": a.base, "n": len(ids), "runs": {}}
    all_runs = {a.base: (bsum, base)} | {r: load_run(r) for r in a.runs}
    if a.flatten_evidence:      # 근거도 평탄화해 다시 판정한 행을 별도 run으로 추가
        summ, rows = all_runs[a.flatten_evidence]
        cs = chunks(find(summ, "index_hash"))
        new = {}
        for i in ids:
            it = items[i]
            rc = [RetrievedChunk(c, cs[c]["doc_id"], cs[c]["text"]) for c in rows[i]["top_chunk_ids"]]
            rk = first_hit_rank(rc, it.doc_id, flatten_tables(it.evidence), answer=it.answer)
            new[i] = dict(rows[i], rank=rk, **{"hit@5": int(rk is not None and rk <= 5), "rr@10": 1 / rk if rk and rk <= 10 else 0.0})
        all_runs[a.flatten_evidence + "+근거평탄화"] = (summ, new)
    for name, (summ, rows) in all_runs.items():
        ih = find(summ, "index_hash", "config_hash.index_hash")
        cs = chunks(ih)
        top5 = [mean([len(cs[c]["text"]) - cs[c].get("meta", {}).get("prefix_chars", 0)
                      for c in rows[i]["top_chunk_ids"][:5] if c in cs]) for i in ids]
        rec = {"index_hash": ih, "chunks": len(cs), "top5_body_chars": round(mean(top5)), "groups": {}}
        for g, gi in groups.items():
            gi = [i for i in gi if i in rows]
            r = {"n": len(gi), "recall5": round(mean([rows[i]["hit@5"] for i in gi]), 3),
                 "mrr10": round(mean([rows[i]["rr@10"] for i in gi]), 3),
                 "recall10": round(mean([int(rows[i]["rank"] is not None and rows[i]["rank"] <= 10) for i in gi]), 3)}
            if name != a.base:
                for k, key in (("d_recall5", "hit@5"), ("d_mrr10", "rr@10")):
                    m, lo, hi = paired(base, rows, gi, key, f"p3-{name}-{g}-{k}")
                    r[k] = [round(m, 3), round(lo, 3), round(hi, 3)]
            rec["groups"][g] = r
        if name == a.strip_prefix:
            hits = 0
            for i in ids:
                it = items[i]
                rc = []
                for cid in rows[i]["top_chunk_ids"][:5]:
                    c = cs[cid]
                    t = c["text"][c.get("meta", {}).get("prefix_chars", 0):]
                    rc.append(RetrievedChunk(chunk_id=cid, doc_id=c["doc_id"], text=t, score=0.0))
                rk = first_hit_rank(rc, it.doc_id, it.evidence, answer=it.answer)
                hits += int(rk is not None)
            rec["recall5_prefix_stripped"] = round(hits / len(ids), 3)
        out["runs"][name] = rec
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
