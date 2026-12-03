"""생성 모델 선정 사람 블라인드 비교(R-053). split의 blind 20문항.

    .venv/bin/python scripts/blind_pairs.py build A_DIR B_DIR     # results/blind/<TAG>/blind.html(화면)·key.json(정답 열쇠)
    .venv/bin/python scripts/blind_pairs.py score TAG <내려받은 blind_TAG.json>

화면에는 모델 이름이나 좌우 배정이 들어가지 않는다(key.json에만). 좌우는 TAG로 시드한 난수로 정한다.
"""
from __future__ import annotations

import hashlib
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ragkit.evalset import load_evalset  # noqa: E402

OUT = ROOT / "results" / "blind"
SPLIT = ROOT / "data" / "evalset" / "human_v0_split.json"


def build(dirs: list[Path]) -> str:
    split = json.loads(SPLIT.read_text(encoding="utf-8"))
    items = {i.q_id: i for i in load_evalset(ROOT / "data/evalset/human_v0.jsonl")}
    runs = []
    for d in dirs:
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        ans = {r["q_id"]: r["answer"] for r in map(json.loads, (d / "answers.jsonl").read_text(encoding="utf-8").splitlines())}
        runs.append({"model": meta["model"], "run_hash": meta["run_hash"], "answers_sha256": hashlib.sha256((d / "answers.jsonl").read_bytes()).hexdigest(), "ans": ans})
    tag = hashlib.sha256(("blind" + "".join(r["answers_sha256"] for r in runs)).encode()).hexdigest()[:12]
    rng = random.Random(tag)
    qids = sorted(split["blind"])
    rng.shuffle(qids)
    pairs, key = [], {}
    for n, q in enumerate(qids, 1):
        flip = rng.random() < 0.5
        left, right = (runs[1], runs[0]) if flip else (runs[0], runs[1])
        pid = f"p{n:02d}"
        i = items[q]
        pairs.append({"pair_id": pid, "question": i.question, "qtype": i.qtype, "reference": i.answer, "evidence": i.evidence,
                      "left": left["ans"][q], "right": right["ans"][q]})
        key[pid] = {"q_id": q, "left": left["model"], "right": right["model"]}
    out = OUT / tag
    out.mkdir(parents=True, exist_ok=True)
    tpl = (Path(__file__).parent / "blind_template.html").read_text(encoding="utf-8")
    html = tpl.replace("__PAIRS__", json.dumps(pairs, ensure_ascii=False).replace("</", "<\\/")).replace("__TAG__", tag)
    (out / "blind.html").write_text(html, encoding="utf-8")
    (out / "key.json").write_text(json.dumps({"tag": tag, "runs": [{k: r[k] for k in ("model", "run_hash", "answers_sha256")} for r in runs],
                                              "split_sha256": hashlib.sha256(SPLIT.read_bytes()).hexdigest(), "pairs": key},
                                             ensure_ascii=False, indent=1), encoding="utf-8")
    print(out / "blind.html", len(pairs), "쌍")
    return tag


def score(tag: str, choices_path: Path) -> dict:
    key = json.loads((OUT / tag / "key.json").read_text(encoding="utf-8"))
    ch = json.loads(choices_path.read_text(encoding="utf-8"))
    if ch.get("tag") != tag:
        raise SystemExit(f"태그 불일치: {ch.get('tag')} != {tag}")
    models = [r["model"] for r in key["runs"]]
    wins = {m: 0 for m in models}
    ties, missing, per = 0, [], []
    for pid, k in key["pairs"].items():
        c = (ch["choices"].get(pid) or {}).get("choice")
        if c is None:
            missing.append(pid)
            continue
        winner = k[c] if c in ("left", "right") else None
        ties += winner is None
        if winner:
            wins[winner] += 1
        per.append({"pair_id": pid, "q_id": k["q_id"], "choice": c, "winner": winner, "memo": (ch["choices"][pid] or {}).get("memo", "")})
    res = {"tag": tag, "n": len(key["pairs"]), "answered": len(per), "missing": missing, "wins": wins, "ties": ties, "pairs": per}
    (OUT / tag / "score.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k != "pairs"}, ensure_ascii=False, indent=1))
    return res


if __name__ == "__main__":
    cmd, *args = sys.argv[1:]
    if cmd == "build":
        build([ROOT / a for a in args])
    else:
        score(args[0], Path(args[1]))
