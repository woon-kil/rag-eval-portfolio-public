"""P6 두 단계 질문 사람 작성(R-140): 작성 화면 만들기와 받은 질문 검사.

    PYTHONPATH=src .venv/bin/python scripts/v2_twohop_write.py build   # data/v2/work/twohop/index.html (원문 포함 → 커밋 안 함)
    PYTHONPATH=src .venv/bin/python scripts/v2_twohop_write.py check <answers.json>   # 받은 질문을 규칙으로 검사

원천: P5에서 사람이 확인한 위임쌍 66개(P5_pair_answers.json 중 deleg=yes·대상 선택).
규칙(질문을 받기 전에 고정, plan/evidence/P6_twohop_protocol.md):
  - 목표 60문항, 한 쌍에 최대 2문항, 한 묶음(component) 최대 9문항(60의 15%)
  - 근거 두 줄 모두 색인된 본문에 글자 그대로 있음(화면에서 줄을 눌러 고르므로 자동 충족, 검사로 다시 확인)
  - 질문에 대상 규정 이름(제목)이 들어가지 않음, 기관 이름이 들어감
  - 질문·대상 근거 어휘 겹침 ≤ 60%(v1과 같은 계산)
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INDEX = ROOT / "data" / "index" / "d70c958fb8da"
SAMPLE = ROOT / "data" / "v2" / "work" / "P5_pair_sample.json"
ANSWERS = ROOT / "plan" / "evidence" / "P5_pair_answers.json"
OUT = ROOT / "data" / "v2" / "work" / "twohop"
TEMPLATE = ROOT / "scripts" / "twohop_template.html"
RULE = {"target": 60, "per_pair": 2, "per_component": 9, "max_overlap": 0.6}


def pairs() -> list[dict]:
    """확인된 위임쌍. component = 확인된 쌍만으로 이은 연결 덩어리(P5 판정의 39개와 같은 계산, 분할 묶음 단위)."""
    S = {x["id"]: x for x in json.loads(SAMPLE.read_text())["items"]}
    A = json.loads(ANSWERS.read_text())["answers"]
    P = [dict(S[i]) for i, a in sorted(A.items()) if a["deleg"] == "yes" and a["target"] not in ("", "__none__")]
    par: dict[str, str] = {}

    def find(v: str) -> str:
        par.setdefault(v, v)
        while par[v] != v:
            par[v] = par[par[v]]
            v = par[v]
        return v
    for p in P:
        par[find(p["src_doc"])] = find(p["auto_target"])
    for p in P:
        p["component"] = find(p["src_doc"])
    return P


def doc_lines() -> dict[str, list[str]]:
    by = defaultdict(list)
    for l in (INDEX / "chunks.jsonl").open():
        c = json.loads(l)
        by[c["doc_id"]].append(c)
    out = {}
    for d, cs in by.items():
        lines = []
        for c in sorted(cs, key=lambda c: c["ord"]):
            body = c["text"][c["meta"].get("prefix_chars", 0):]
            # 관대한 HWP 읽기가 깨진 글자를 U+FFFD로 바꾼 곳(I-070, 4자)은 게시 서버가 받지 않아 □로 표시.
            # 검사도 같은 줄 목록으로 하므로 일치 판정은 그대로이고, 동결 때는 줄 번호로 원문 줄을 가져온다.
            lines += [x.strip().replace("\ufffd", "\u25a1") for x in body.split("\n") if x.strip()]
        out[d] = lines
    return out


def titles() -> dict[str, tuple[str, str]]:
    import csv
    t = {}
    for p in sorted((ROOT / "data" / "manifests").glob("*.csv")):
        for r in csv.DictReader(p.open()):
            if r.get("doc_id"):
                t[r["doc_id"]] = (r.get("org", ""), r.get("title", ""))
    return t


def norm(s: str) -> str:
    return re.sub(r"\s", "", s)


def src_line(lines: list[str], surface: str, context: str) -> int:
    """출발 문서에서 참조 표현이 든 줄. 여러 개면 P5 확인 화면의 문맥과 가장 많이 겹치는 줄."""
    ctx = norm(context)
    cand = [i for i, x in enumerate(lines) if norm(surface) in norm(x)]
    if not cand:
        return -1
    def score(i):  # 줄을 10자 조각으로 나눠 문맥에 든 조각 수
        x = norm(lines[i])
        return sum(1 for k in range(0, max(len(x) - 9, 1), 5) if x[k:k + 10] in ctx)
    return max(cand, key=score)


def build() -> None:
    P = pairs()
    L = doc_lines()
    T = titles()
    items, docs = [], {}
    for p in P:
        s, t = p["src_doc"], p["auto_target"]
        si = src_line(L[s], p["surface"], p["context"])
        items.append({"id": p["id"], "comp": p["component"], "org": p["org"], "src": s, "src_title": p["src_title"],
                      "surface": p["surface"], "src_line": si, "tgt": t, "tgt_title": T.get(t, ("", ""))[1]})
        docs[s] = L[s]
        docs[t] = L[t]
    comp_n = Counter(x["comp"] for x in items)
    comps = {c: i + 1 for i, c in enumerate(sorted(comp_n))}
    for x in items:
        x["comp_no"] = comps[x["comp"]]
    data = {"rule": RULE, "items": items, "docs": docs}
    miss = [x["id"] for x in items if x["src_line"] < 0]
    html = TEMPLATE.read_text().replace("/*DATA*/", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "index.html").write_text(html)
    print(json.dumps({"pairs": len(items), "components": len(comps), "docs": len(docs),
                      "chars": sum(len(x) for v in docs.values() for x in v), "src_line_missing": miss,
                      "bytes": len(html.encode())}, ensure_ascii=False))


def overlap(q: str, ev: str) -> float:
    from ragkit.evalset import lexical_overlap  # v1과 같은 계산
    return lexical_overlap(q, ev)


def check(path: str) -> int:
    A = json.loads(Path(path).read_text())
    A = A.get("answers", A)
    P = {p["id"]: p for p in pairs()}
    L = doc_lines()
    T = titles()
    probs, qs = [], []
    for k, a in sorted(A.items()):
        if a.get("skip"):
            continue
        pid = k.split("-")[0]
        p = P.get(pid)
        if not p:
            probs.append((k, "없는 쌍"))
            continue
        q, ans = a.get("q", "").strip(), a.get("answer", "").strip()
        if not q or not ans:
            probs.append((k, "질문·답 비어 있음"))
            continue
        se, te = a.get("src_ev", ""), a.get("tgt_ev", "")
        if norm(se) not in "".join(map(norm, L[p["src_doc"]])) or not se:
            probs.append((k, "출발 근거가 본문에 없음"))
        if norm(te) not in "".join(map(norm, L[p["auto_target"]])) or not te:
            probs.append((k, "대상 근거가 본문에 없음"))
        tt = T.get(p["auto_target"], ("", ""))[1]
        if tt and norm(tt) in norm(q):
            probs.append((k, f"질문에 대상 규정 이름({tt})"))
        org = re.sub(r"[()（）]|\(주", "", p["org"])
        if norm(org)[:4] not in norm(q):
            probs.append((k, "질문에 기관 이름 없음"))
        ov = overlap(q, te)
        if ov > RULE["max_overlap"]:
            probs.append((k, f"어휘 겹침 {ov:.0%}"))
        qs.append((k, pid, p["component"]))
    per_pair = Counter(x[1] for x in qs)
    per_comp = Counter(x[2] for x in qs)
    probs += [(p, f"한 쌍 {n}문항") for p, n in per_pair.items() if n > RULE["per_pair"]]
    probs += [(c, f"한 묶음 {n}문항") for c, n in per_comp.items() if n > RULE["per_component"]]
    print(json.dumps({"questions": len(qs), "target": RULE["target"], "pairs_used": len(per_pair),
                      "components_used": len(per_comp), "max_component": max(per_comp.values(), default=0),
                      "skipped": sum(1 for a in A.values() if a.get("skip")), "problems": probs}, ensure_ascii=False, indent=1))
    return 0 if not probs and len(qs) >= RULE["target"] else 1


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "build":
        build()
    elif cmd == "check":
        sys.exit(check(sys.argv[2]))
    else:
        print(__doc__)
        sys.exit(2)
