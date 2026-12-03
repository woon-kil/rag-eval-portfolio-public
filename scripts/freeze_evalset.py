"""평가셋 v1 동결(P2): 사람 88(human_v0 50 + v1 38) + 합성 218 = 306문항, dev/test 분할(R-070).

    .venv/bin/python scripts/freeze_evalset.py plan      # 합치기·분할 결과만 보여 줌(파일 안 씀)
    .venv/bin/python scripts/freeze_evalset.py freeze    # data/evalset/evalset_v1.jsonl + .lock.json (이미 있으면 거부)

규칙(분할 결과를 보기 전에 고정):
- 출처: human_v0.jsonl(동결본), work/v1/questions_v1.jsonl(사람 v1, 검사 통과본),
  work/synth/<TAG>/selected_rw.jsonl 중 사람 검수 결과(review_result.json) '통과'만. 검수에서 고친 문항은 0건.
- 무답 문항의 답은 형식 정의대로 "문서에 없음"으로 통일(사람이 '문서에 답없음' 등으로 적은 것 포함).
- q_id: human_v0는 그대로 h001~h050, 사람 v1은 v001~, 합성은 s001~(검수 화면 순서).
- 분할: test 비율 TEST_RATIO(사람 결정 40%). human_v0 50문항은 결과를 이미 본 문항이라 dev 고정.
  같은 문서의 질문은 한쪽에만 둔다(무답은 문항 하나가 한 묶음). human_v0가 쓴 문서의 질문은 dev.
  나머지 묶음을 SEED로 섞은 뒤, 층(종류×출처)별 test 목표(층 전체의 40%)에 모자란 만큼을 채우는 묶음부터 test로 보낸다.
"""
from __future__ import annotations

import collections
import hashlib
import importlib.util
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragkit.config import index_hash, load_config  # noqa: E402
from ragkit.evalset import EvalItem, composition_report, load_evalset, save_evalset  # noqa: E402

WORK = ROOT / "data" / "evalset" / "work"
OUT = ROOT / "data" / "evalset" / "evalset_v1.jsonl"
SYNTH_TAG = "b3afc3159d27"
TEST_RATIO = 0.40
SEED = "evalset-v1"
NO_ANSWER = "문서에 없음"


def gather() -> tuple[list[dict], dict]:
    rows, origin = [], {}
    for i in load_evalset(ROOT / "data/evalset/human_v0.jsonl"):
        rows.append({**i.__dict__}); origin[i.q_id] = {"from": "human_v0", "id": i.q_id}
    for n, r in enumerate(map(json.loads, (WORK / "v1/questions_v1.jsonl").read_text(encoding="utf-8").splitlines()), 1):
        q = f"v{n:03d}"
        rows.append({"q_id": q, "question": r["question"].strip(), "doc_id": r["doc_id"], "evidence": r["evidence"], "answer": r["answer"].strip(),
                     "qtype": r["qtype"], "split": "dev", "source": "human"})
        origin[q] = {"from": "human_v1", "id": r["q_id"], "card": r.get("card")}
    d = WORK / "synth" / SYNTH_TAG
    res = json.loads((d / "review_result.json").read_text(encoding="utf-8"))["results"]
    n = 0
    for x in map(json.loads, (d / "selected_rw.jsonl").read_text(encoding="utf-8").splitlines()):
        v = res[x["cand_id"]]
        if v["v"] == "탈락":
            continue
        n += 1
        q = f"s{n:03d}"
        rows.append({"q_id": q, "question": (v.get("question") or x["question"]).strip(), "doc_id": x["doc_id"] if x["qtype"] != "unanswerable" else None,
                     "evidence": x["evidence"] or None, "answer": (v.get("answer") or x["answer"]).strip(), "qtype": x["qtype"],
                     "split": "dev", "source": "synthetic"})
        origin[q] = {"from": "synthetic", "id": x["cand_id"], "review": v["v"], "rewritten": "question_orig" in x}
    for r in rows:
        if r["qtype"] == "unanswerable":
            r.update(doc_id=None, evidence=None, answer=NO_ANSWER)
    return rows, origin


def split(rows: list[dict]) -> list[dict]:
    fixed_docs = {r["doc_id"] for r in rows if r["q_id"].startswith("h") and r["doc_id"]}
    stratum = lambda r: (r["qtype"], r["source"])
    total = collections.Counter(stratum(r) for r in rows)
    groups = collections.defaultdict(list)
    for r in rows:
        if not r["q_id"].startswith("h") and (r["doc_id"] or r["q_id"]) not in fixed_docs:
            groups[r["doc_id"] or r["q_id"]].append(r)
    elig = collections.Counter(stratum(r) for g in groups.values() for r in g)
    # 층별 목표 = 층 전체의 40%(옮길 수 있는 문항까지). dev 고정 때문에 모자란 몫은 여유 있는 층에 여유 비율대로 나눠
    # 전체 test가 306의 40%가 되게 한다.
    want = round(TEST_RATIO * len(rows))
    target = {s: min(elig[s], round(TEST_RATIO * total[s])) for s in total}
    short = want - sum(target.values())
    spare = {s: elig[s] - target[s] for s in total if elig[s] > target[s]}
    for s in sorted(spare, key=lambda s: -spare[s]):
        add = min(spare[s], round(short * spare[s] / max(1, sum(spare.values()))) or (1 if short > 0 else 0))
        target[s] += add
    while sum(target.values()) < want and any(elig[s] > target[s] for s in total):   # 반올림으로 남은 몫
        s = max((s for s in total if elig[s] > target[s]), key=lambda s: elig[s] - target[s]); target[s] += 1
    keys = sorted(groups)
    random.Random(SEED).shuffle(keys)
    got = collections.Counter()
    for slack in (0, 1):                     # 1차: 목표를 넘지 않는 묶음만, 2차: 층마다 1개까지 넘는 것 허용
        for k in keys:
            g = groups[k]
            if g[0]["split"] == "test" or sum(got.values()) >= want:
                continue
            c = collections.Counter(stratum(r) for r in g)
            if any(got[s] < target[s] for s in c) and all(got[s] + n <= target[s] + slack for s, n in c.items()):
                for r in g:
                    r["split"] = "test"; got[stratum(r)] += 1
    return rows


def plan() -> tuple[list[dict], dict]:
    rows, origin = split(gather()[0]), gather()[1]
    items = [EvalItem(**r) for r in rows]
    rep = composition_report(items)
    rep["by_split_stratum"] = {f"{q}/{s}": dict(collections.Counter(i.split for i in items if (i.qtype, i.source) == (q, s)))
                               for q, s in sorted({(i.qtype, i.source) for i in items})}
    docs = collections.defaultdict(set)
    for i in items:
        if i.doc_id:
            docs[i.doc_id].add(i.split)
    rep["docs_in_both_splits"] = sum(len(v) > 1 for v in docs.values())
    return rows, {"report": rep, "origin": origin}


def freeze() -> None:
    lock = OUT.with_suffix(".lock.json")
    if OUT.exists() or lock.exists():
        raise SystemExit("이미 동결됨: evalset_v1은 바꾸지 않음(새 판은 v2로)")
    rows, info = plan()
    save_evalset([EvalItem(**r) for r in rows], OUT)
    items = load_evalset(OUT)              # 형식 검증
    srcs = {"human_v0": ROOT / "data/evalset/human_v0.jsonl", "human_v1": WORK / "v1/questions_v1.jsonl",
            "synth_selected": WORK / "synth" / SYNTH_TAG / "selected_rw.jsonl", "synth_review": WORK / "synth" / SYNTH_TAG / "review_result.json"}
    lock.write_text(json.dumps({
        "version": "evalset-v1", "path": str(OUT.relative_to(ROOT)), "sha256": hashlib.sha256(OUT.read_bytes()).hexdigest(), "n": len(items),
        "index_hash": index_hash(load_config(ROOT / "configs" / "base.yaml")),
        "split_rule": {"test_ratio": TEST_RATIO, "seed": SEED, "human_v0": "dev 고정", "group": "doc_id(무답은 문항)",
                       "stratum": "qtype×source", "decided": "R-070 사람 'test 약 40% (권장)'"},
        "sources_sha256": {k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in srcs.items()},
        "normalize": "무답 답변을 '문서에 없음'으로 통일", "report": info["report"], "origin": info["origin"],
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(OUT, len(items), json.dumps(info["report"], ensure_ascii=False))


if __name__ == "__main__":
    if sys.argv[1] == "plan":
        print(json.dumps(plan()[1]["report"], ensure_ascii=False, indent=1))
    else:
        freeze()
