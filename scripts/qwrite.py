"""사람 작성 질문 v0(R-039): 작성 화면 만들기와 받은 질문 검사.

    .venv/bin/python scripts/qwrite.py pool     # 근거 후보 추출 → data/evalset/work/pool.json (문서당 문장 3·표 행 2, 결정적)
    .venv/bin/python scripts/qwrite.py build    # data/evalset/work/qwrite.html (원문이 들어가므로 커밋하지 않음)
                                                # answers_draft.json이 있으면 근거·답변 초안 카드로 넣음(R-041)
    .venv/bin/python scripts/qwrite.py check data/evalset/work/questions_v0.jsonl
    .venv/bin/python scripts/qwrite.py assemble <내려받은.jsonl> data/evalset/work/selection_v0.json   # 선택 45 + 무답 → questions_v0_final.jsonl
    .venv/bin/python scripts/qwrite.py freeze data/evalset/work/questions_v0.jsonl   # 검사 통과 시에만 v0 동결

조건(질문을 받기 전에 고정): 50문항, 표 질문 ≥ 13(25%), 무답 4~6(약 10%), split=dev, source=human,
근거는 색인된 본문(설정 파서 출력)에 글자 그대로 있어야 함(공백 무시), 질문·근거 어휘 겹침 ≤ 60%.
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ragkit import indexer  # noqa: E402
from ragkit.config import index_hash, load_config  # noqa: E402
from ragkit.evalset import load_evalset  # noqa: E402

WORK = ROOT / "data" / "evalset" / "work"
TARGET = {"total": 50, "table_min": 13, "unanswerable": (4, 6), "max_overlap": 0.6}


def doc_texts(cfg: dict) -> list[dict]:
    from ragkit.parsers import BlockType, build_adapters, parse_with_fallback
    adapters = build_adapters(cfg["parser"]["chain"])
    out = []
    for r in indexer.manifest_rows():
        res = parse_with_fallback(indexer.FILES / f"{r['doc_id']}.{r['ext']}", r["doc_id"], adapters)
        if not res.document:
            continue
        out.append({"doc_id": r["doc_id"], "org": r["org"], "title": r["title"], "ext": r["ext"],
                    "tables": sum(b.type == BlockType.TABLE for b in res.document.blocks),
                    "md": res.document.to_markdown()})
    return sorted(out, key=lambda d: (d["org"], d["title"]))


RULE = re.compile(r"(이내|이상|이하|한도|초과|미만|지급|하여야|할 수 있다|한다|된다|본다)")


def _h(s: str) -> int:
    import hashlib
    return int(hashlib.sha256(s.encode()).hexdigest(), 16)


def pool_for(doc: dict) -> list[list]:
    """문서 하나의 근거 후보: 규정 문장(숫자 포함, '다.'로 끝남) 최대 3, 숫자 있는 표 행 최대 2. [종류, 표 머리, 근거]."""
    L = doc["md"].split("\n")
    fc = [l.strip() for l in L if not l.startswith("|") and 40 <= len(l.strip()) <= 220 and re.search(r"\d", l)
          and RULE.search(l) and re.search(r"다\.(\s*<[^>]*>)?\s*$", l.strip())]
    out = [["f", None, l] for l in sorted(fc, key=lambda l: _h(doc["doc_id"] + l))[:3]]
    rows, i = [], 0
    while i < len(L):
        if not L[i].startswith("|"):
            i += 1
            continue
        blk = []
        while i < len(L) and L[i].startswith("|"):
            if not re.match(r"^\|\s*:?-{3}", L[i]):
                blk.append(L[i])
            i += 1
        if len(blk) < 3:
            continue
        for r in blk[1:]:
            cells = [c.strip() for c in r.strip().strip("|").split("|")]
            ne = [c for c in cells if c]
            if (len(ne) >= 2 and len(ne) >= 0.6 * len(cells) and re.search(r"\d", r) and re.search(r"[가-힣]{2,}", r)
                    and not re.search(r"제정|개정|\d{4}\s*\.\s*\d", r) and len(r) < 240):
                rows.append(["t", blk[0], r.strip()])
    return out + sorted(rows, key=lambda o: _h(doc["doc_id"] + o[2]))[:2]


def make_pool(docs: list[dict]) -> dict:
    return {d["doc_id"]: {"org": d["org"], "title": d["title"], "items": pool_for(d)} for d in docs}


def cards_from(docs: list[dict], pool: dict, answers: dict) -> list[dict]:
    """answers 키 'k.j' = pool의 k번째 문서·j번째 후보. 근거 주변 문맥을 붙인 카드."""
    by_id = {d["doc_id"]: d for d in docs}
    keys = list(pool)
    cards = []
    for key, ans in answers.items():
        if key.startswith("_"):
            continue
        k, j = (int(x) for x in key.split("."))
        doc_id = keys[k]
        kind, header, ev = pool[doc_id]["items"][j]
        L = [l for l in by_id[doc_id]["md"].split("\n") if l.strip()]
        at = next(n for n, l in enumerate(L) if l.strip() == ev)
        ctx = [header, ev] if kind == "t" else L[max(0, at - 2): at + 3]
        cards.append({"card": key, "doc_id": doc_id, "qtype": "table" if kind == "t" else "fact",
                      "evidence": ev, "answer": ans, "context": ctx})
    return cards


def build() -> Path:
    docs = doc_texts(load_config(ROOT / "configs" / "base.yaml"))
    cards = []
    if (WORK / "answers_draft.json").exists():
        pool = json.loads((WORK / "pool.json").read_text(encoding="utf-8"))
        cards = cards_from(docs, pool, json.loads((WORK / "answers_draft.json").read_text(encoding="utf-8")))
    tpl = (Path(__file__).parent / "qwrite_template.html").read_text(encoding="utf-8")
    WORK.mkdir(parents=True, exist_ok=True)
    out = WORK / "qwrite.html"
    out.write_text(fill(tpl, docs, cards, "v0", {"total": 50, "table_min": 13, "unans_lo": 4, "unans_hi": 6}, 5), encoding="utf-8")
    print(out, len(docs), "문서", len(cards), "카드")
    return out


def fill(tpl: str, docs: list, cards: list, ver: str, target: dict, unans: int, tip: str = "") -> str:
    js = lambda x: json.dumps(x, ensure_ascii=False).replace("</", "<\\/")
    return (tpl.replace("__DOCS__", js(docs)).replace("__CARDS__", js(cards)).replace("__VER__", ver)
            .replace("__TARGET__", js(target)).replace("__UNANS__", str(unans)).replace("__TIP__", tip))


def squash(s: str) -> str:
    return re.sub(r"\s+", "", s.replace("|", " ")).replace("---", "")


def words(s: str) -> list[str]:
    return re.findall(r"[가-힣A-Za-z0-9]{2,}", s)


def check(path: Path, texts: dict[str, str] | None = None) -> list[str]:
    """문제 목록(비어 있으면 통과). texts: doc_id → 색인 본문(테스트에서 주입)."""
    items = load_evalset(path)
    if texts is None:
        texts = {d["doc_id"]: d["md"] for d in doc_texts(load_config(ROOT / "configs" / "base.yaml"))}
    prob = []
    n = len(items)
    c = Counter(i.qtype for i in items)
    if n != TARGET["total"]:
        prob.append(f"문항 수 {n} (목표 {TARGET['total']})")
    if c["table"] < TARGET["table_min"]:
        prob.append(f"표 질문 {c['table']} (13 이상)")
    lo, hi = TARGET["unanswerable"]
    if not lo <= c["unanswerable"] <= hi:
        prob.append(f"무답 {c['unanswerable']} ({lo}~{hi})")
    for i in items:
        if i.split != "dev" or i.source != "human":
            prob.append(f"{i.q_id}: split/source는 dev/human이어야 함")
        if not i.answerable:
            continue
        if i.doc_id not in texts:
            prob.append(f"{i.q_id}: 색인에 없는 문서 {i.doc_id}")
            continue
        if squash(i.evidence) not in squash(texts[i.doc_id]):
            prob.append(f"{i.q_id}: 근거가 색인 본문에 글자 그대로 없음")
        ev, qw = set(words(i.evidence)), words(i.question)
        ov = sum(w in ev for w in qw) / max(1, len(qw))
        if ov > TARGET["max_overlap"]:
            prob.append(f"{i.q_id}: 질문·근거 어휘 겹침 {ov:.0%}")
    dup = [q for q, k in Counter(i.question.strip() for i in items).items() if k > 1]
    prob += [f"같은 질문 중복: {q}" for q in dup]
    return prob


def assemble(download: Path, selection: Path, out: Path | None = None) -> Path:
    """선택 목록(selection.v0)의 답 있는 문항 + 내려받은 파일의 무답 문항(selection.convert로 전환 가능)을 합쳐 h001부터 다시 번호를 매긴다.
    selection.edits = {q_id: [찾을 글자, 바꿀 글자]}(사람이 허락한 오타 수정만). 빠진 문항은 v1 후보 파일로 따로 둔다."""
    rows = [json.loads(x) for x in download.read_text(encoding="utf-8").splitlines() if x.strip()]
    sel = json.loads(selection.read_text(encoding="utf-8"))
    by_id = {r["q_id"]: r for r in rows}
    picked = []
    for qid in sel["v0"]:
        r = dict(by_id[qid])
        if qid in sel.get("edits", {}):
            a, b = sel["edits"][qid]
            if a not in r["question"]:
                raise SystemExit(f"{qid}: 고칠 글자 '{a}'가 질문에 없음")
            r["question"] = r["question"].replace(a, b)
        picked.append(r)
    conv = sel.get("convert", {})          # {q_id: {qtype, doc_id, evidence, answer}}: 무답이 아니었던 질문의 전환(사람 결정)
    for r in rows:
        if r["qtype"] != "unanswerable":
            continue
        r = dict(r)
        if r["q_id"] in conv:
            c = conv[r["q_id"]]
            r.update({k: c[k] for k in ("qtype", "doc_id", "evidence", "answer")})
        picked.append(r)
    for n, r in enumerate(picked, 1):
        r["q_id"] = f"h{n:03d}"
    out = out or WORK / "questions_v0_final.jsonl"
    out.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in picked) + "\n", encoding="utf-8")
    v1 = [by_id[q] for q in sel["v1"]]
    (WORK / "questions_v1_candidates.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in v1) + "\n", encoding="utf-8")
    print(out, len(picked), "문항 / v1 후보", len(v1))
    return out


def freeze(src: Path) -> Path:
    """검사 통과한 파일을 data/evalset/human_v0.jsonl로 복사하고 해시 잠금. 이미 있으면 거부(동결 후 변경 금지)."""
    import hashlib
    import shutil
    dst = ROOT / "data" / "evalset" / "human_v0.jsonl"
    lock = dst.with_suffix(".lock.json")
    if dst.exists() or lock.exists():
        raise SystemExit("이미 동결됨: human_v0는 바꾸지 않음(새 판은 v1로)")
    if p := check(src):
        raise SystemExit("검사 실패:\n" + "\n".join(p))
    shutil.copyfile(src, dst)
    lock.write_text(json.dumps({"version": "human-v0", "path": str(dst.relative_to(ROOT)),
                                "sha256": hashlib.sha256(dst.read_bytes()).hexdigest(), "n": len(load_evalset(dst)),
                                "index_hash": index_hash(load_config(ROOT / "configs" / "base.yaml")),
                                "authoring": "질문: 사람 작성. 근거·답변: AI 초안(answers_draft.json) 확인·수정 후 사람이 저장(R-041)",
                                "selection": (json.loads((WORK / "selection_v0.json").read_text(encoding="utf-8"))
                                              if (WORK / "selection_v0.json").exists() else None),
                                "answers_draft_sha256": (hashlib.sha256((WORK / "answers_draft.json").read_bytes()).hexdigest()
                                                         if (WORK / "answers_draft.json").exists() else None)},
                               ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(dst, lock)
    return dst


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "pool":
        WORK.mkdir(parents=True, exist_ok=True)
        pl = make_pool(doc_texts(load_config(ROOT / "configs" / "base.yaml")))
        (WORK / "pool.json").write_text(json.dumps(pl, ensure_ascii=False), encoding="utf-8")
        print(sum(len(v["items"]) for v in pl.values()), "후보")
    elif cmd == "build":
        build()
    elif cmd == "assemble":
        assemble(Path(sys.argv[2]), Path(sys.argv[3]))
    elif cmd == "freeze":
        freeze(Path(sys.argv[2]))
    else:
        p = check(Path(sys.argv[2]))
        print("통과" if not p else "\n".join(p))
        sys.exit(1 if p else 0)
