"""평가셋 v2 묶기·분할(P6, R-156). 규칙: plan/evidence/P6_twohop_protocol.md '평가셋 v2 묶기·분할 규칙'.

    .venv/bin/python scripts/freeze_evalset_v2.py plan   # 묶고 나눈 결과를 data/v2/work/evalset/에 쓰고 요약만 보여 줌
    .venv/bin/python scripts/freeze_evalset_v2.py lock   # 사람 승인 뒤: 같은 결과를 다시 만들어 해시가 같으면 잠금 파일 작성

평가셋 파일은 규정 원문 줄(근거)이 들어 있어 커밋하지 않는다(data/v2/work/evalset/). 커밋하는 잠금 파일
(data/evalset/evalset_v2.lock.json)에는 해시·문항 ID·종류·출처·분할·묶음만 둔다.
"""
from __future__ import annotations

import collections
import hashlib
import json
import math
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
from ragkit.evalset import EvalItem, load_evalset, save_evalset  # noqa: E402
import v2_onehop_select as OS  # noqa: E402
import v2_twohop_review as TR  # noqa: E402
import v2_twohop_write as TW  # noqa: E402
import v2_withhold_check as WC  # noqa: E402

W = ROOT / "data" / "v2" / "work"
OUT_DIR = W / "evalset"
OUT = OUT_DIR / "evalset_v2.jsonl"
LOCK = ROOT / "data" / "evalset" / "evalset_v2.lock.json"
SEED = "evalset-v2"
RATIO = {"twohop": (0.40, 0.15, 0.45), "other": (0.50, 0.20, 0.30)}   # dev, holdout, test
MAX_GROUP_SHARE = 0.15
NO_ANSWER = "문서에 없음"
NATURAL_ANSWER = "제공된 규정에는 답이 없습니다. 「{src}」는 이 내용을 「{tgt}」에 따르도록 하는데, 「{tgt}」는 검색 대상에 없습니다."


def jload(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


class Lines:
    """근거 줄 확인: v2f 문서 줄에 글자 그대로(공백 무시) 있어야 한다."""

    def __init__(self):
        self.v2f = WC.lines_v2f()
        self.norm = {d: {TW.norm(x) for x in ls} for d, ls in self.v2f.items()}

    def check(self, doc: str, line: str, qid: str) -> str:
        if doc not in self.v2f:
            raise SystemExit(f"{qid}: 문서가 v2f에 없음 {doc}")
        if TW.norm(line) not in self.norm[doc]:
            raise SystemExit(f"{qid}: 근거 줄이 v2f 문서 줄에 없음 ({doc})")
        return line


def build() -> list[EvalItem]:
    L = Lines()
    old = TW.doc_lines()                      # 초안 때 줄 번호의 기준(v2e, v2f와 남은 문서 줄이 같음)
    T = TW.titles()
    items: list[EvalItem] = []

    # 1) 한 번에 답: v1 재사용(문서가 v2f에 있고 근거가 글자 그대로 남은 것)
    v1 = load_evalset(ROOT / "data/evalset/evalset_v1.jsonl")
    for x in v1:
        if x.qtype == "unanswerable":
            continue
        if x.doc_id in L.v2f and any(TW.norm(x.evidence) in n for n in [TW.norm("".join(L.v2f[x.doc_id]))]):
            items.append(EvalItem(x.q_id, x.question, x.doc_id, x.evidence, x.answer, x.qtype, "dev", x.source,
                                  meta={"from": "v1", "v1_split": x.split}))
    # 2) 한 번에 답 합성 24(사람 검수, S02 근거 바로잡음 반영)
    for x in jload(W / "onehop/synth" / OS.TAG / "selected.json"):
        items.append(EvalItem(f"v2{x['key'].lower()}", x["question"], x["doc_id"], L.check(x["doc_id"], x["evidence"], x["key"]),
                              x["answer"], x["qtype"], "dev", "synthetic", meta={"from": f"synth:{OS.TAG}:{x['key']}", "review": x["review"]}))

    # 3) 두 단계 62 = Claude 초안 33(사람 수정안 2 포함) + 사람 작성 29(건너뛰기 동의 W003-1 제외)
    s = (TR.WORK / "index.html").read_text(encoding="utf-8")
    D = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', s, re.S).group(1).replace("<\\/", "</"))
    meta = {x["id"]: x for x in D["items"]}
    remap = jload(W / "twohop/remap_v2f.json")
    aux = jload(W / "twohop/review/aux_evidence.json")
    fix = jload(W / "twohop/review/review_result.json")["fix"]
    hq = jload(W / "notarget/withhold/human_qa.json")
    hline = jload(W / "notarget/withhold/human_tgt_i.json")
    skipped = {x["key"] for x in TR.SKIPS if not x.get("info")}
    claude = {x["key"]: x for x in TR.data()["items"]}
    twohop: dict[str, EvalItem] = {}
    keys = sorted(set(claude) | {k for k in hq if k not in skipped})
    for k in keys:
        m = meta[k[:4]]
        tgt, src = m["tgt"], m["src"]
        if k in claude:
            c = claude[k]
            q, a, tline, sline = c["q"], c["answer"], c["tgt_line"], c["src_line"]
            src_kind = "human" if c["kind"] == "사람 문항 수정안" else "claude_draft"
            if k in fix:
                q, a = fix[k]["q"], fix[k]["answer"]
        else:
            q, a = hq[k]["q"], hq[k]["answer"]
            tline, sline, src_kind = D["docs"][tgt][hline[k]], None, "human"
        if k in remap:
            tgt = remap[k]["tgt_to"][0]
        mm = {"from": k, "src_doc": src, "src_title": m["src_title"], "tgt_title": m["tgt_title"], "comp": m["comp_no"]}
        if sline:
            mm["src_line"] = sline
        if k in claude and claude[k]["kind"] == "사람 문항 수정안":
            mm["fixed_by"] = "Claude 작은 수정(사람 문항)"
        if k in aux["aux_tgt_i"]:
            mm["aux_evidence"] = [D["docs"][m["tgt"]][aux["aux_tgt_i"][k]]]
        it = EvalItem(k, q, tgt, L.check(tgt, tline, k), a, "twohop", "dev", src_kind, meta=mm)
        items.append(it)
        twohop[k] = it

    # 4) 참조 대상 없음 20(문항별 제외) + 자연 결측 참고 5(점수 제외)
    for x in jload(W / "notarget/withhold/drafts.json"):
        th = twohop[x["from_twohop"]]
        items.append(EvalItem(x["id"], x["q"], None, None, x["answer"], "notarget", "dev", th.source,
                              exclude_docs=tuple(x["exclude_docs"]), meta={"from_twohop": x["from_twohop"], "comp": th.meta["comp"],
                                                                           "src_doc": th.meta["src_doc"]}))
    nd = {d["key"]: d for d in jload(W / "notarget/drafts.json")}
    for x in jload(W / "notarget/natural_selected.json")["items"]:
        d = nd[x["key"]]
        items.append(EvalItem(f"NN{x['key'][1:]}", d["q"], None, None, NATURAL_ANSWER.format(src=T[d["src_doc"]][1], tgt=d["target"]),
                              "notarget", "dev", "claude_draft",
                              meta={"natural": True, "report_only": True, "src_doc": d["src_doc"], "target": d["target"],
                                    "label": "공개 목록에 없는 참조"}))

    # 5) 개정 추적 30 = 초안 18(고침 2) + 합성 12
    rfix = jload(W / "revision/review/review_result.json")["fix"]
    for x in jload(W / "revision/drafts.json"):
        q, a = (rfix[x["rid"]]["q"], rfix[x["rid"]]["answer"]) if x["rid"] in rfix else (x["q"], x["answer"])
        mm = {"old_value": x["old_value"], "old_key": x["old_key"], "line": x["line"]}
        if x["rid"] in aux.get("aux_tgt_i_revision", {}):
            mm["aux_evidence"] = [old[x["doc"]][j] for j in aux["aux_tgt_i_revision"][x["rid"]]]
        items.append(EvalItem(x["rid"], q, x["doc"], L.check(x["doc"], old[x["doc"]][x["line"]], x["rid"]), a, "revision", "dev",
                              "claude_draft", meta=mm))
    syn = {c["rid"]: c for c in jload(W / "revision/synth/26b17d2d1236/candidates.json")}
    for rid in jload(W / "revision/synth/26b17d2d1236/pick12.json")["pick"]:
        c = syn[rid]
        items.append(EvalItem(rid, c["q"], c["doc"], L.check(c["doc"], old[c["doc"]][c["line"]], rid), c["answer"], "revision", "dev",
                              "synthetic", meta={"old_value": c["old_value"], "old_key": c["old_key"], "line": c["line"],
                                                 "from": "synth:26b17d2d1236"}))

    # 6) 답 없음 30(v1 재사용)
    orgs = {re.sub(r"\s|\(주\)|㈜", "", T[d][0])[:5] for d in L.v2f if d in T}
    for x in v1:
        if x.qtype != "unanswerable":
            continue
        inside = any(o in re.sub(r"\s", "", x.question) for o in orgs)
        items.append(EvalItem(x.q_id, x.question, None, None, NO_ANSWER, "unanswerable", "dev", x.source,
                              meta={"from": "v1", "v1_split": x.split, "org_in_corpus": inside}))
    ids = [i.q_id for i in items]
    dup = [k for k, n in collections.Counter(ids).items() if n > 1]
    if dup:
        raise SystemExit(f"q_id 중복: {dup}")
    return items


def family(i: EvalItem) -> str:
    return "twohop" if i.qtype == "twohop" or (i.qtype == "notarget" and not i.meta.get("natural")) else "other"


def groups(items: list[EvalItem], fallback: bool = False) -> dict[str, str]:
    parent: dict[str, str] = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        parent[find(a)] = find(b)

    for i in items:
        node = f"q:{i.q_id}"
        find(node)
        if i.qtype == "unanswerable":
            continue
        if fallback:
            if family(i) == "twohop":
                union(node, f"comp:{i.meta['comp']}")
            elif i.doc_id:
                union(node, f"doc:{i.doc_id}")
            elif i.meta.get("src_doc"):
                union(node, f"doc:{i.meta['src_doc']}")
            continue
        for d in (i.doc_id, i.meta.get("src_doc")):
            if d:
                union(node, f"doc:{d}")
        if "comp" in i.meta:
            union(node, f"comp:{i.meta['comp']}")
        if i.meta.get("from_twohop"):
            union(node, f"q:{i.meta['from_twohop']}")
    roots = {i.q_id: find(f"q:{i.q_id}") for i in items}
    name = {r: f"g{n:03d}" for n, r in enumerate(sorted(set(roots.values())), 1)}
    return {q: name[r] for q, r in roots.items()}


def split(items: list[EvalItem]) -> tuple[list[EvalItem], dict]:
    g = groups(items)
    sizes = collections.Counter(g.values())
    fallback = max(sizes.values()) > MAX_GROUP_SHARE * len(items)
    if fallback:
        g = groups(items, fallback=True)
        sizes = collections.Counter(g.values())
    stratum = {i.q_id: (i.qtype, i.source) for i in items}
    fam = {i.q_id: family(i) for i in items}
    by_s = collections.Counter(stratum.values())
    fam_of_s = {stratum[i.q_id]: fam[i.q_id] for i in items}
    target = {}
    for s, n in by_s.items():
        dv, ho, te = RATIO[fam_of_s[s]]
        target[s] = {"test": round(n * te), "holdout": round(n * ho)}
    members = collections.defaultdict(list)
    for i in items:
        members[g[i.q_id]].append(i)
    order = sorted(members)
    random.Random(SEED).shuffle(order)
    no_test = {gid for gid, ms in members.items() if any(m.meta.get("v1_split") == "dev" for m in ms)}
    cur = {"test": collections.Counter(), "holdout": collections.Counter()}
    assign = {}
    # '모자란 만큼 채우기': 1차는 어느 층도 목표를 넘기지 않는 묶음만, 2차는 남은 부족분이 묶음의 절반 이상일 때
    for sp in ("test", "holdout"):
        for strict in (True, False):
            for gid in order:
                if gid in assign or (sp == "test" and gid in no_test):
                    continue
                ms = members[gid]
                cnt = collections.Counter(stratum[m.q_id] for m in ms)
                if strict:
                    ok = all(cur[sp][s] + n <= target[s][sp] for s, n in cnt.items())
                else:
                    need = sum(min(n, max(0, target[s][sp] - cur[sp][s])) for s, n in cnt.items())
                    ok = need * 2 > len(ms)
                if ok:
                    assign[gid] = sp
                    for s, n in cnt.items():
                        cur[sp][s] += n
    out = []
    for i in items:
        sp = assign.get(g[i.q_id], "dev")
        out.append(EvalItem(i.q_id, i.question, i.doc_id, i.evidence, i.answer, i.qtype, sp, i.source,
                            exclude_docs=i.exclude_docs, meta={**i.meta, "group": g[i.q_id]}))
    rep = {"n": len(out), "groups": len(members), "largest_group": max(sizes.values()), "fallback_grouping": fallback,
           "v1_dev_groups_kept_out_of_test": len(no_test)}
    return out, rep


def report(items: list[EvalItem]) -> dict:
    t = collections.defaultdict(collections.Counter)
    for i in items:
        t[f"{i.qtype}/{i.source}"][i.split] += 1
        t["합계"][i.split] += 1
    return {k: dict(v) for k, v in sorted(t.items())}


def make() -> tuple[list[EvalItem], dict]:
    items, rep = split(build())
    rep["by_type_source_split"] = report(items)
    return items, rep


def main(argv: list[str]) -> int:
    mode = argv[1] if len(argv) > 1 else "plan"
    items, rep = make()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    save_evalset(items, OUT)
    sha = hashlib.sha256(OUT.read_bytes()).hexdigest()
    rep["sha256"] = sha
    (OUT_DIR / "split_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    if mode == "lock":
        if LOCK.exists():
            raise SystemExit("이미 잠금 파일이 있음 — 잠근 뒤에는 바꾸지 않는다")
        LOCK.write_text(json.dumps({
            "version": "evalset-v2", "path": str(OUT.relative_to(ROOT)), "sha256": sha, "n": len(items),
            "index_hash": "9c6962076c81", "rule": "plan/evidence/P6_twohop_protocol.md '평가셋 v2 묶기·분할 규칙'",
            "seed": SEED, "ratio": RATIO, "report": rep,
            "items": [{"q_id": i.q_id, "qtype": i.qtype, "source": i.source, "split": i.split, "group": i.meta["group"],
                       **({"report_only": True} if i.meta.get("report_only") else {})} for i in items]},
            ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"잠금: {LOCK}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
