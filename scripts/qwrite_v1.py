"""사람 작성 질문 v1 32개(R-061, R-067): 작성 화면과 받은 질문 검사.

    .venv/bin/python scripts/qwrite_v1.py build                         # data/evalset/work/v1/qwrite_v1.html (원문 포함, 커밋 안 함)
    .venv/bin/python scripts/qwrite_v1.py check <내려받은 questions_v1.jsonl>

구성(질문을 받기 전에 고정):
- 후보(questions_v1_candidates.jsonl 16개 중 합성 통과 질문과 근거가 같은 2개(h035·h040)를 뺀 14, R-068): 기존 질문을 미리 채운 카드.
  넓은 질문 4개(selection_v0.json의 vague)는 다시 쓰기 표시.
- 새 질문 18: 확장 코퍼스(corpus_p0 밖) 문서의 근거·답변 초안 카드 20장(answers_draft.json) 중 14개 안팎 + 무답 3~5개([문서] 탭).
- 조건: 38문항(새 카드 20장을 모두 써서 R-069로 32→38), 후보 카드 모두 포함, 새 문서 질문 >= 32 - 후보 수 - 무답 수, 무답 3~5, split=dev, source=human.
  근거는 마스킹 색인 본문에 글자 그대로(공백 무시), 질문·근거 어휘 겹침 <= 60%, 합성 질문 근거와 같은 줄 금지.
- 문서 본문은 마스킹 색인 청크를 이어 만든 텍스트(synth_questions.doc_texts)로, 평가에 쓰는 색인과 같다.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "data" / "evalset" / "work"
V1 = WORK / "v1"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


qw, sq = _load("qwrite"), _load("synth_questions")
TARGET = {"total": 38, "table_min": 0, "unans_lo": 3, "unans_hi": 5}
SYNTH_TAG = "b3afc3159d27"
VAGUE_NOTE = "넓은 질문입니다. 근거(노란 부분)가 답이 되도록 구체적으로 다시 써 주세요."
CAND_NOTE = "기존에 쓰신 질문입니다. 다듬을 곳이 있으면 고치고 저장하세요."
TIP = ("<b>v1</b>: '후보' 카드 14개는 예전에 쓰신 질문을 다듬기, '새' 카드 20장 중 14장쯤 질문 쓰기, "
       "[문서] 탭에서 무답 4개쯤(확장 문서 위주). 합계 38개(무답 4 포함)면 됩니다.<br>")


def index_hash() -> str:
    return sq.config.index_hash(sq.config.load_config(ROOT / "configs" / "base.yaml"))


def docs_and_texts() -> tuple[list[dict], dict[str, str]]:
    texts = sq.doc_texts(index_hash())
    meta = {r["doc_id"]: r for r in sq.indexer.manifest_rows()}
    docs = [{"doc_id": d, "org": meta[d]["org"], "title": meta[d]["title"], "ext": meta[d]["ext"],
             "tables": sum(1 for l in t.split("\n") if l.startswith("| ---")), "md": t} for d, t in texts.items()]
    return sorted(docs, key=lambda d: (d["org"], d["title"])), texts


def context(md: str, ev: str, table: bool) -> list[str]:
    L = [l for l in md.split("\n") if l.strip()]
    at = next(n for n, l in enumerate(L) if l.strip() == ev.strip())
    if table:
        hdr = next((L[k - 1] for k in range(at, 0, -1) if L[k].startswith("| ---")), None)
        return [hdr, ev] if hdr else [ev]
    return L[max(0, at - 2): at + 3]


def synth_evidence() -> set[str]:
    sel = sq.OUT / SYNTH_TAG / "selected_rw.jsonl"
    return {qw.squash(x["evidence"]) for x in map(json.loads, sel.read_text(encoding="utf-8").splitlines()) if x["evidence"]}


def candidates() -> list[dict]:
    """v1 후보 중 합성 질문과 근거가 같은 것을 뺀다(같은 문항 중복 방지, R-068)."""
    se = synth_evidence()
    rows = [json.loads(l) for l in (WORK / "questions_v1_candidates.jsonl").read_text(encoding="utf-8").splitlines()]
    return [r for r in rows if qw.squash(r["evidence"]) not in se]


def cards() -> list[dict]:
    docs, texts = docs_and_texts()
    md = {d["doc_id"]: d["md"] for d in docs}
    vague = set(json.loads((WORK / "selection_v0.json").read_text(encoding="utf-8"))["vague"])
    out = []
    for r in candidates():
        ev = next(l for l in md[r["doc_id"]].split("\n") if qw.squash(l) and qw.squash(r["evidence"]) in qw.squash(l)) \
            if r["evidence"].strip() not in md[r["doc_id"]] else r["evidence"]
        out.append({"card": f"c-{r['q_id']}", "group": "후보", "doc_id": r["doc_id"], "qtype": r["qtype"], "evidence": r["evidence"],
                    "answer": r["answer"], "question": r["question"], "note": VAGUE_NOTE if r["q_id"] in vague else CAND_NOTE,
                    "context": context(md[r["doc_id"]], ev, r["qtype"] == "table")})
    for c in json.loads((V1 / "answers_draft.json").read_text(encoding="utf-8"))["cards"]:
        out.append({**c, "group": "새", "context": context(md[c["doc_id"]], c["evidence"], c["qtype"] == "table")})
    return out


def build() -> Path:
    docs, _ = docs_and_texts()
    cs = cards()
    tpl = (ROOT / "scripts" / "qwrite_template.html").read_text(encoding="utf-8")
    V1.mkdir(parents=True, exist_ok=True)
    out = V1 / "qwrite_v1.html"
    out.write_text(qw.fill(tpl, docs, cs, "v1", TARGET, 4, TIP), encoding="utf-8")
    print(out, len(docs), "문서", len(cs), "카드", dict(Counter(c["group"] for c in cs)))
    return out


def check(path: Path, texts: dict[str, str] | None = None, synth_ev: set[str] | None = None,
          cand_ids: set[str] | None = None, new_docs: set[str] | None = None) -> list[str]:
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if texts is None:
        texts = docs_and_texts()[1]
    if synth_ev is None:
        synth_ev = synth_evidence()
    if cand_ids is None:
        cand_ids = {f"c-{r['q_id']}" for r in candidates()}
    if new_docs is None:
        p0 = set((ROOT / "data/manifests/corpus_p0.txt").read_text(encoding="utf-8").split())
        new_docs = set(texts) - p0
    prob, c = [], Counter(r["qtype"] for r in rows)
    if len(rows) != TARGET["total"]:
        prob.append(f"문항 수 {len(rows)} (목표 {TARGET['total']})")
    if not TARGET["unans_lo"] <= c["unanswerable"] <= TARGET["unans_hi"]:
        prob.append(f"무답 {c['unanswerable']} ({TARGET['unans_lo']}~{TARGET['unans_hi']})")
    got = {r.get("card") for r in rows}
    if miss := sorted(cand_ids - got):
        prob.append(f"후보 카드 빠짐: {', '.join(miss)}")
    n_new = sum(1 for r in rows if r["qtype"] != "unanswerable" and r["doc_id"] in new_docs and r.get("card") not in cand_ids)
    if n_new < TARGET["total"] - len(cand_ids) - c["unanswerable"]:
        prob.append(f"새 문서 질문 {n_new} (최소 {TARGET['total'] - len(cand_ids) - c['unanswerable']})")
    for r in rows:
        if r.get("split") != "dev" or r.get("source") != "human":
            prob.append(f"{r['q_id']}: split/source는 dev/human이어야 함")
        if r["qtype"] == "unanswerable":
            if r.get("doc_id") or r.get("evidence"):
                prob.append(f"{r['q_id']}: 무답은 문서·근거를 비워야 함")
            continue
        if r["doc_id"] not in texts:
            prob.append(f"{r['q_id']}: 색인에 없는 문서")
            continue
        ev = qw.squash(r["evidence"] or "")
        if not ev or ev not in qw.squash(texts[r["doc_id"]]):
            prob.append(f"{r['q_id']}: 근거가 색인 본문에 글자 그대로 없음")
        if ev in synth_ev:
            prob.append(f"{r['q_id']}: 합성 질문과 같은 근거")
        evw, qws = set(qw.words(r["evidence"] or "")), qw.words(r["question"])
        ov = sum(w in evw for w in qws) / max(1, len(qws))
        if ov > 0.6:
            prob.append(f"{r['q_id']}: 질문·근거 어휘 겹침 {ov:.0%}")
    prob += [f"같은 질문 중복: {q}" for q, k in Counter(r["question"].strip() for r in rows).items() if k > 1]
    return prob


if __name__ == "__main__":
    if sys.argv[1] == "build":
        build()
    else:
        p = check(Path(sys.argv[2]))
        print("통과" if not p else "\n".join(p))
        sys.exit(1 if p else 0)
