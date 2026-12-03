"""P6 한 번에 답(one-hop) 합성 질문 24개용 후보(P-015). v1 합성(synth_questions.py)과 같은 지시문·스키마·모델을 쓰고,
재료만 v2에서 새로 들어온 문서로 바꾼다. 맥북에서 실행(OpenAI 키는 .env, 출력하지 않음).

    PYTHONPATH=src .venv/bin/python scripts/v2_onehop_synth.py prepare                          # 요청 + 최악 비용(호출 없음)
    PYTHONPATH=src .venv/bin/python scripts/v2_onehop_synth.py smoke  TAG --cap C --approval R-xxx
    PYTHONPATH=src .venv/bin/python scripts/v2_onehop_synth.py submit TAG --cap C --approval R-xxx
    PYTHONPATH=src .venv/bin/python scripts/v2_onehop_synth.py fetch  TAG

규칙(호출 전에 고정):
- 재료: 색인 v2f(9c6962076c81) 문서 중 v1 코퍼스(base.yaml)에 없던 문서. 기관별로 돌아가며(시드 20261202) N_DOCS개.
- 문서마다 발췌 4,000자(v1과 같은 방식: 표가 있으면 표 줄이 들어가게), 질문 1개: 발췌에 표가 있으면 table, 없으면 fact.
- 자동 검사: v1 검사(근거 줄이 발췌와 글자 일치 등) + 기관 이름 + 질문·근거 겹침 ≤ 0.35. 통과분을 사람 검수 후 24개 확정.
결과: data/v2/work/onehop/synth/<TAG>/ (원문 포함, 커밋 안 함), 지출: plan/evidence/api_spend.jsonl
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import synth_questions as SQ  # noqa: E402
from ragkit import api_cost, config  # noqa: E402
from ragkit.evalset import lexical_overlap  # noqa: E402

INDEX = "9c6962076c81"
N_DOCS = 40
SEED = 20261202
MAX_OVERLAP = 0.35
OUT = ROOT / "data/v2/work/onehop/synth"
LEDGER = SQ.LEDGER
MODEL, MAX_OUTPUT_TOKENS = SQ.MODEL, SQ.MAX_OUTPUT_TOKENS


def prompt_hash() -> str:
    return hashlib.sha256((SQ.prompt_hash() + INDEX + str(N_DOCS) + str(SEED) + str(MAX_OVERLAP) + "excerpt:table-fact-half").encode()).hexdigest()[:12]


def doc_texts() -> dict[str, str]:
    """v2 구조 청킹은 청크 오프셋(meta.start/end)이 없어 v1 이어붙이기를 못 쓴다 → 두 단계 화면과 같은 줄 목록을 줄바꿈으로 잇는다."""
    import v2_twohop_write as TW
    TW.INDEX = ROOT / "data/index" / INDEX
    return {d: "\n".join(ls) for d, ls in TW.doc_lines().items()}


def fact_excerpt(text: str, rng: random.Random) -> tuple[int, str]:
    """본문 질문용 발췌: 표 줄을 뺀 본문 줄 하나를 시드로 골라 그 줄이 가운데 오게 4,000자."""
    if len(text) <= SQ.EXCERPT_CHARS:
        return 0, text
    pos, cand = 0, []
    for ln in text.split("\n"):
        if not SQ.TABLE_LINE.match(ln) and len(ln) >= 20:
            cand.append(pos)
        pos += len(ln) + 1
    anchor = rng.choice(cand) if cand else rng.randrange(len(text))
    start = max(0, min(anchor - SQ.EXCERPT_CHARS // 2, len(text) - SQ.EXCERPT_CHARS))
    nl = text.rfind("\n", 0, start + 1)
    start = nl + 1 if nl >= 0 and start - nl < 300 else start
    seg = text[start:start + SQ.EXCERPT_CHARS]
    cut = seg.rfind("\n")
    return start, seg[:cut] if cut > SQ.EXCERPT_CHARS * 0.8 else seg


def titles() -> dict[str, tuple[str, str]]:
    import v2_twohop_write as TW
    return TW.titles()


def choose(texts: dict[str, str], T: dict) -> list[str]:
    v1 = set(config.corpus_doc_ids(config.load_config(ROOT / "configs/base.yaml")))
    new = sorted(d for d in texts if d not in v1)
    by = collections.defaultdict(list)
    rng = random.Random(SEED)
    for d in new:
        by[T[d][0]].append(d)
    for o in by:
        rng.shuffle(by[o])
    orgs = sorted(by)
    rng.shuffle(orgs)
    pick = []
    while len(pick) < N_DOCS and any(by.values()):
        for o in orgs:
            if by[o] and len(pick) < N_DOCS:
                pick.append(by[o].pop())
    return pick


def prepare() -> str:
    texts = doc_texts()
    T = titles()
    docs = choose(texts, T)
    lines, plan_docs = [], []
    for i, d in enumerate(docs):
        rng = random.Random(f"{prompt_hash()}:{d}")
        want = "table" if i % 2 == 0 else "fact"     # 표·본문 반반을 노림(v1 방식은 표가 있으면 늘 표 줄에 발췌를 맞춰 표로 쏠림)
        if want == "table":
            start, seg = SQ.excerpt(texts[d], rng)
        else:
            start, seg = fact_excerpt(texts[d], rng)
        has_table = any(SQ.TABLE_LINE.match(l) and not set(l) <= set("|-: ") for l in seg.split("\n"))
        kind = "table" if want == "table" and has_table else "fact"
        org, title = T[d]
        user = f"[기관]\n{org}\n\n[규정명]\n{title}\n\n[발췌]\n{seg}\n\n[요청]\n다음 종류로 질문 1개: {kind}"
        body = {"model": MODEL, "max_output_tokens": MAX_OUTPUT_TOKENS, "reasoning": {"effort": SQ.REASONING_EFFORT},
                "input": [{"role": "system", "content": SQ.SYSTEM}, {"role": "user", "content": user}],
                "text": {"format": {"type": "json_schema", "name": "questions", "strict": True, "schema": SQ.SCHEMA}}}
        lines.append({"custom_id": d, "method": "POST", "url": "/v1/responses", "body": body})
        plan_docs.append({"doc_id": d, "org": org, "start": start, "chars": len(seg), "kind": kind,
                          "excerpt_sha256": hashlib.sha256(seg.encode()).hexdigest()})
    tag = hashlib.sha256((prompt_hash() + ",".join(docs)).encode()).hexdigest()[:12]
    out = OUT / tag
    out.mkdir(parents=True, exist_ok=True)
    (out / "batch_input.jsonl").write_text("\n".join(json.dumps(l, ensure_ascii=False) for l in lines) + "\n", encoding="utf-8")
    bodies = [json.dumps(l["body"], ensure_ascii=False) for l in lines]
    worst = {m: api_cost.worst_case_usd(MODEL, m, bodies, MAX_OUTPUT_TOKENS) for m in ("batch", "standard")}
    plan = {"tag": tag, "prompt_hash": prompt_hash(), "v1_prompt_hash": SQ.prompt_hash(), "index_hash": INDEX, "model": MODEL,
            "docs": len(docs), "orgs": len({p["org"] for p in plan_docs}), "kinds": dict(collections.Counter(p["kind"] for p in plan_docs)),
            "worst_case": worst, "price_source": api_cost.PRICES[MODEL]["source"], "excerpts": plan_docs}
    (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in plan.items() if k != "excerpts"}, ensure_ascii=False, indent=1))
    return tag


def _segs(tag: str) -> dict[str, tuple[str, str]]:
    plan = json.loads((OUT / tag / "plan.json").read_text(encoding="utf-8"))
    texts = doc_texts()
    return {p["doc_id"]: (texts[p["doc_id"]][p["start"]:p["start"] + p["chars"]], p["kind"], p["org"]) for p in plan["excerpts"]}


def smoke(tag: str, cap: float, approval: str) -> None:
    out = OUT / tag
    line = json.loads((out / "batch_input.jsonl").read_text(encoding="utf-8").splitlines()[0])
    worst = api_cost.worst_case_usd(MODEL, "standard", [json.dumps(line["body"], ensure_ascii=False)], MAX_OUTPUT_TOKENS)
    api_cost.check_budget(worst["usd_upper"], cap, LEDGER, approval)
    resp = SQ.client().responses.create(**line["body"]).model_dump()
    q, u = SQ.parse_output(resp)
    cost = api_cost.usd(MODEL, "standard", u.get("input_tokens", 0), u.get("output_tokens", 0))
    api_cost.record(LEDGER, {"date": time.strftime("%Y-%m-%d %H:%M"), "approval": approval, "purpose": f"한 번에 답 합성 형식 확인 1건({tag})",
                             "mode": "standard", "requests": 1, "usd_upper": worst["usd_upper"], "input_tokens": u.get("input_tokens", 0),
                             "output_tokens": u.get("output_tokens", 0), "usd_actual": round(cost, 6)})
    (out / "smoke.json").write_text(json.dumps({"custom_id": line["custom_id"], "questions": q, "usage": u}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("형식", "정상" if q else "실패", "| 질문", len(q or []), "| 토큰", u.get("input_tokens"), u.get("output_tokens"), "| 비용 $", round(cost, 5))


def submit(tag: str, cap: float, approval: str) -> None:
    out = OUT / tag
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    if (out / "batch.json").exists():
        raise SystemExit("이미 제출함")
    left = api_cost.check_budget(plan["worst_case"]["batch"]["usd_upper"], cap, LEDGER, approval)
    c = SQ.client()
    f = c.files.create(file=(out / "batch_input.jsonl").open("rb"), purpose="batch")
    b = c.batches.create(input_file_id=f.id, endpoint="/v1/responses", completion_window="24h", metadata={"tag": tag, "approval": approval})
    (out / "batch.json").write_text(json.dumps({"batch_id": b.id, "submitted": time.strftime("%Y-%m-%d %H:%M"), "approval": approval,
                                                "cap": cap, "left_before": left}, indent=1), encoding="utf-8")
    print("제출", b.id, "| 최악 $", plan["worst_case"]["batch"]["usd_upper"], "| 남은 예산 $", left)


def fetch(tag: str) -> None:
    out = OUT / tag
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    info = json.loads((out / "batch.json").read_text(encoding="utf-8"))
    c = SQ.client()
    b = c.batches.retrieve(info["batch_id"])
    print("상태", b.status, b.request_counts)
    if b.status != "completed":
        return
    raw = c.files.content(b.output_file_id).text
    (out / "batch_output.jsonl").write_text(raw, encoding="utf-8")
    S = _segs(tag)
    tin = tout = 0
    cands = []
    for line in raw.splitlines():
        r = json.loads(line)
        q, u = SQ.parse_output((r.get("response") or {}).get("body") or {})
        tin += u.get("input_tokens", 0); tout += u.get("output_tokens", 0)
        d = r["custom_id"]
        seg, kind, org = S[d]
        for x in q or [{"qtype": kind, "question": "", "answer": "", "evidence": ""}]:
            why = SQ.check(x, seg, [kind])
            if not why and org.replace("(주)", "")[:4] not in x["question"].replace(" ", ""):
                why = "기관 이름 없음"
            if not why and lexical_overlap(x["question"], x["evidence"]) > MAX_OVERLAP:
                why = f"겹침 {lexical_overlap(x['question'], x['evidence']):.2f}"
            cands.append({"doc_id": d, "org": org, **x, "drop": why})
    cost = api_cost.usd(MODEL, "batch", tin, tout)
    api_cost.record(LEDGER, {"date": time.strftime("%Y-%m-%d %H:%M"), "approval": info["approval"], "purpose": f"한 번에 답 합성 {plan['docs']}건({tag})",
                             "mode": "batch", "requests": plan["docs"], "usd_upper": plan["worst_case"]["batch"]["usd_upper"],
                             "input_tokens": tin, "output_tokens": tout, "usd_actual": round(cost, 6)})
    (out / "candidates.json").write_text(json.dumps(cands, ensure_ascii=False, indent=1), encoding="utf-8")
    ok = [x for x in cands if not x["drop"]]
    print(f"후보 {len(cands)} | 통과 {len(ok)} | 비용 $ {cost:.4f} | 버림 이유 {collections.Counter(x['drop'] for x in cands if x['drop'])}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "smoke", "submit", "fetch"])
    ap.add_argument("tag", nargs="?")
    ap.add_argument("--cap", type=float)
    ap.add_argument("--approval")
    a = ap.parse_args()
    if a.cmd == "prepare":
        prepare()
    elif a.cmd == "fetch":
        fetch(a.tag)
    else:
        if not (a.cap and a.approval):
            raise SystemExit("--cap과 --approval이 필요")
        (smoke if a.cmd == "smoke" else submit)(a.tag, a.cap, a.approval)
