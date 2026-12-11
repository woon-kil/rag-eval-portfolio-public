"""평가셋 v3 묶기·분할(P10). 규칙: plan/state.json P10 산출물, plan/evidence/P10_review_protocol.md (결과 보기 전 고정).

    .venv/bin/python scripts/freeze_evalset_v3.py plan   # data/v3/work/evalset/에 쓰고 요약만 보여 줌
    .venv/bin/python scripts/freeze_evalset_v3.py lock   # 사람 승인 뒤: 같은 결과를 다시 만들어 잠금 파일 작성

- 평가셋 v3 = 평가셋 v2 전 문항(그대로) + 새 문항(합성 aae5833eab21 중 검수 채택분).
- 새 문항 채택(P-025): 사람 판정이 있으면 사람(맞음·고침 채택, 버림 제외, 고침은 사람이 고친 글), 없으면
  에이전트 맞음(표본 밖)을 채택. 표본 15 중 어긋남 2개 이상이면 전수 전환이 필요하므로 멈춘다.
- 분할: 문서 단위(새 문항은 문서당 1개), 시드 20261205로 섞어 holdout v3 = max(20, ceil(채택/3)), 나머지 dev.
- 묶음(group): 새 문항은 문서마다 새 묶음 g3NNN. v2 문서를 쓰지 않으므로 v2 묶음과 겹치지 않는다.
평가셋 파일은 근거 원문 줄이 있어 커밋하지 않는다(data/v3/work/evalset/). 잠금 파일에는 해시·ID·종류·분할·묶음만.
"""
from __future__ import annotations

import collections
import hashlib
import json
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from ragkit.evalset import EvalItem, load_evalset, save_evalset  # noqa: E402

TAG = "aae5833eab21"
W3 = ROOT / "data/v3/work"
REV = W3 / "onehop/review"
OUT_DIR = W3 / "evalset"
OUT = OUT_DIR / "evalset_v3.jsonl"
V2 = ROOT / "data/v2/work/evalset/evalset_v2.jsonl"
LOCK = ROOT / "data/evalset/evalset_v3.lock.json"
SEED = 20261205
MIN_HOLDOUT = 20


def jload(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def accepted() -> tuple[list[dict], dict]:
    C = [c for c in jload(W3 / f"onehop/synth/{TAG}/candidates.json") if not c["drop"]]
    keyed = {f"S{n:02d}": c for n, c in enumerate(C, 1)}
    A, S = jload(REV / "agent.json"), jload(REV / "sample.json")
    H = {k: v for k, v in jload(REV / "human_result.json")["results"].items() if v.get("v")}
    need = set(S["must"]) | set(S["sample"])
    if missing := sorted(need - set(H)):
        raise SystemExit(f"사람 판정이 빠짐: {missing}")
    mis = [k for k in S["sample"] if H[k]["v"] != "맞음"]
    if len(mis) >= 2:
        raise SystemExit(f"표본 어긋남 {len(mis)}개(≥2) → 규약상 전수 사람 검수로 전환해야 함: {mis}")
    out, how = [], collections.Counter()
    for k, c in keyed.items():
        if k in H:
            v = H[k]["v"]
            if v == "버림":
                how["사람 버림"] += 1
                continue
            q, a = (H[k].get("q") or c["question"], H[k].get("a") or c["answer"]) if v == "고침" else (c["question"], c["answer"])
            out.append({**c, "key": k, "question": q.strip(), "answer": a.strip(), "review": f"사람 {v}"})
            how[f"사람 {v}"] += 1
        else:
            assert k in S["auto_accept"] and A[k]["v"] == "맞음" and A[k]["sure"], k
            out.append({**c, "key": k, "review": "에이전트 맞음(표본 밖)"})
            how["에이전트 맞음(표본 밖)"] += 1
    return out, {"sample_mismatch": mis, "how": dict(how)}


def build() -> tuple[list[EvalItem], dict]:
    v2 = load_evalset(V2)
    v2_docs = {i.doc_id for i in v2 if i.doc_id} | {i.meta.get("src_doc") for i in v2 if isinstance(i.meta, dict)}
    new, rep = accepted()
    docs = sorted({x["doc_id"] for x in new})
    assert len(docs) == len(new), "새 문항은 문서당 1개여야 함"
    assert not (set(docs) & v2_docs), "v2 문서와 겹침"
    rng = random.Random(SEED)
    order = docs[:]
    rng.shuffle(order)
    n_hold = max(MIN_HOLDOUT, math.ceil(len(new) / 3))
    hold = set(order[:n_hold])
    gid = {d: f"g3{n:03d}" for n, d in enumerate(sorted(docs), 1)}
    items = list(v2)
    for n, x in enumerate(sorted(new, key=lambda x: x["key"]), 1):
        items.append(EvalItem(f"v3s{n:03d}", x["question"], x["doc_id"], x["evidence"], x["answer"], x["qtype"],
                              "holdout" if x["doc_id"] in hold else "dev", "synthetic",
                              meta={"from": "v3", "synth_tag": TAG, "synth_key": x["key"], "review": x["review"], "group": gid[x["doc_id"]]}))
    rep.update({"v2_items": len(v2), "new_items": len(new), "holdout_v3": n_hold, "dev_added": len(new) - n_hold,
                "new_by_split_type": {f"{t}/{s}": c for (t, s), c in sorted(collections.Counter(
                    (i.qtype, i.split) for i in items if i.meta.get("from") == "v3").items())}})
    return items, rep


def main(argv: list[str]) -> int:
    mode = argv[1] if len(argv) > 1 else "plan"
    items, rep = build()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    save_evalset(items, OUT)
    sha = hashlib.sha256(OUT.read_bytes()).hexdigest()
    rep["sha256"] = sha
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    if mode == "lock":
        if LOCK.exists():
            raise SystemExit("이미 잠금 파일이 있음 — 잠근 뒤에는 바꾸지 않는다")
        LOCK.write_text(json.dumps({
            "version": "evalset-v3", "path": str(OUT.relative_to(ROOT)), "sha256": sha, "n": len(items),
            "index_hash": "9c6962076c81", "rule": "plan/state.json P10, plan/evidence/P10_review_protocol.md",
            "seed": SEED, "report": rep,
            "items": [{"q_id": i.q_id, "qtype": i.qtype, "source": i.source, "split": i.split,
                       "group": (i.meta or {}).get("group"), **({"from": "v3"} if (i.meta or {}).get("from") == "v3" else {})}
                      for i in items]}, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"잠금: {LOCK}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
