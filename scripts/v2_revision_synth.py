"""P6 개정 추적 합성 문항 후보(P-014). 맥북에서 실행(OpenAI 키는 .env, 출력하지 않음).

    PYTHONPATH=src .venv/bin/python scripts/v2_revision_synth.py prepare                           # 요청 만들기 + 최악 비용(호출 없음)
    PYTHONPATH=src .venv/bin/python scripts/v2_revision_synth.py smoke  TAG --cap 0.55 --approval R-150
    PYTHONPATH=src .venv/bin/python scripts/v2_revision_synth.py submit TAG --cap 0.55 --approval R-150
    PYTHONPATH=src .venv/bin/python scripts/v2_revision_synth.py fetch  TAG                        # 결과·실제 비용 기록, 자동 검사

규칙(호출 전에 고정, 프롬프트 해시로 남김, plan/evidence/P6_twohop_protocol.md '개정 추적 합성'):
- 재료: P5에서 사람이 '바뀜'으로 확인한 조문 중 Claude 초안에 안 쓴 21개. 조문마다 요청 1개, 질문 1개.
- 모델에 주는 것: 기관·규정명, 옛 판 조문(직전 판), 현재 판 같은 조문의 줄들(색인 v2f 9c6962076c81). 검색 결과 없음.
- 근거는 현재 판 줄 하나를 글자 그대로. 자동 검사: 근거 줄 일치, 옛 값 문구가 근거 줄에 없음, 기관 이름, 겹침 ≤ 0.35,
  답에 옛 판을 알아야 하는 말(없어졌/바뀌었/변경되/예전 등) 없음. 통과분을 사람 검수 후 12개 확정.
결과: data/v2/work/revision/synth/<TAG>/ (원문 포함, 커밋 안 함), 지출: plan/evidence/api_spend.jsonl (커밋)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import v2_twohop_write as TW  # noqa: E402
TW.INDEX = ROOT / "data/index/9c6962076c81"          # 색인 v2f(P-013)
import v2_revision_draft as RD  # noqa: E402
import synth_questions as SQ  # noqa: E402  (client·parse_output 재사용)
from ragkit import api_cost  # noqa: E402

MODEL = "gpt-6.1-sol"
MAX_OUTPUT_TOKENS = 3000
REASONING_EFFORT = "low"
LEDGER = ROOT / "plan/evidence/api_spend.jsonl"
OUT = ROOT / "data/v2/work/revision/synth"
ART = re.compile(r"^제\s*\d+\s*조(\s*의\s*\d+)?\s*\(")
STALE = re.compile(r"없어졌|없어지|바뀌었|바뀐|변경되|변경됐|개정되|개정돼|예전|종전|과거")

SYSTEM = """당신은 공공기관 내부 규정 검색 시스템의 평가 질문을 만드는 사람입니다.
이 질문은 '규정이 개정돼 내용이 바뀐 조문'을 시스템이 지금 판 기준으로 답하는지 재는 데 씁니다.
[옛 판 조문]과 [현재 판 줄]만 보고 만드세요. 일반 상식이나 다른 기관 규정으로 보충하지 마세요.

규칙
- 질문은 실제 직원이 물을 법한 한국어 한 문장(필요하면 짧은 덧붙임 한 문장). 기관명을 넣는다.
- 옛 판과 현재 판이 다른 내용(금액·기간·횟수·대상·조건)을 겨냥한다. 옛 판과 현재 판이 같은 내용을 묻지 않는다.
- 질문 끝에 "예전엔 ○였다던데"처럼 옛 판 값을 덧붙여도 된다(직원이 들은 옛 정보). 덧붙일지는 자연스러운 쪽으로 고른다.
- 현재 판 줄의 문장을 그대로 베끼지 말고 직원이 쓸 말로 바꿔 묻는다. 조문 번호로 묻지 않는다.
- evidence는 [현재 판 줄] 가운데 답이 있는 한 줄을 글자 하나 바꾸지 않고 그대로 옮긴다(앞의 번호 표시 "L12:"는 빼고).
- answer는 현재 판 내용만으로 한두 문장. 조건·예외가 여러 개면 "등"으로 묶지 말고 모두 적는다.
- answer에 "없어졌다·바뀌었다·예전에는" 같은 말을 쓰지 않는다(검색 시스템은 현재 판만 볼 수 있음).
- old_value에는 옛 판에서 이 질문의 답에 해당하던 값을 짧게 적고, old_key에는 옛 판 조문에만 있는 짧은 문구(현재 판 줄에는 없는 것)를 글자 그대로 적는다. 옛 판에 해당 내용이 없었으면 old_value는 "규정 없음", old_key는 빈 문자열.
- 좋은 질문을 만들 수 없으면(바뀐 것이 표기뿐 등) skip을 true로 하고 이유를 reason에 적는다."""
SCHEMA = {"type": "object", "properties": {
    "skip": {"type": "boolean"}, "reason": {"type": "string"},
    "question": {"type": "string"}, "answer": {"type": "string"}, "evidence": {"type": "string"},
    "old_value": {"type": "string"}, "old_key": {"type": "string"}},
    "required": ["skip", "reason", "question", "answer", "evidence", "old_value", "old_key"], "additionalProperties": False}


def prompt_hash() -> str:
    return hashlib.sha256((SYSTEM + json.dumps(SCHEMA, sort_keys=True) + MODEL + str(MAX_OUTPUT_TOKENS) + REASONING_EFFORT).encode()).hexdigest()[:12]


def pick_doc(it: dict, T: dict, L: dict) -> str:
    ds = RD.find_doc(it, T, L)
    exact = [d for d in ds if TW.norm(T[d][1]) == TW.norm(re.sub(r"[()]", "", it["reg"]))]
    if len(exact) != 1:
        raise SystemExit(f"{it['id']}: 현재 판 문서를 하나로 못 정함 {ds}")
    return exact[0]


def article_lines(lines: list[str], art: str) -> tuple[int, list[str]]:
    a = TW.norm(art)
    starts = [j for j, x in enumerate(lines) if TW.norm(x).startswith(a + "(")]   # "제66조의 2(" 같은 띄어쓰기 차이 무시
    if not starts:
        raise SystemExit(f"조문 {art}을 현재 판에서 못 찾음")
    j = starts[0]
    k = next((k for k in range(j + 1, len(lines)) if ART.match(lines[k])), len(lines))
    return j, lines[j:min(k, j + 40)]


def pool() -> list[str]:
    used = {d["rid"] for d in json.loads((ROOT / "data/v2/work/revision/drafts.json").read_text())}
    return [r for r in sorted(RD.items()) if r not in used]


def prepare() -> str:
    I, T, L = RD.items(), RD.titles(), TW.doc_lines()
    lines_out, plan_items = [], []
    for r in pool():
        it = I[r]
        d = pick_doc(it, T, L)
        j0, arts = article_lines(L[d], it["article"])
        cur = "\n".join(f"L{j0 + n}: {x}" for n, x in enumerate(arts))
        user = (f"[기관]\n{T[d][0]}\n\n[규정명]\n{T[d][1]}\n\n[옛 판 조문] (시행 {it['prev_eff']})\n{it['prev_text']}\n\n"
                f"[현재 판 줄] (시행 {it['cur_eff']})\n{cur}\n\n[요청]\n질문 1개")
        body = {"model": MODEL, "max_output_tokens": MAX_OUTPUT_TOKENS, "reasoning": {"effort": REASONING_EFFORT},
                "input": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                "text": {"format": {"type": "json_schema", "name": "revision_question", "strict": True, "schema": SCHEMA}}}
        lines_out.append({"custom_id": r, "method": "POST", "url": "/v1/responses", "body": body})
        plan_items.append({"rid": r, "doc": d, "line0": j0, "n_lines": len(arts)})
    tag = hashlib.sha256((prompt_hash() + "9c6962076c81" + ",".join(p["rid"] for p in plan_items)).encode()).hexdigest()[:12]
    out = OUT / tag
    out.mkdir(parents=True, exist_ok=True)
    (out / "batch_input.jsonl").write_text("\n".join(json.dumps(l, ensure_ascii=False) for l in lines_out) + "\n", encoding="utf-8")
    bodies = [json.dumps(l["body"], ensure_ascii=False) for l in lines_out]
    worst = {m: api_cost.worst_case_usd(MODEL, m, bodies, MAX_OUTPUT_TOKENS) for m in ("batch", "standard")}
    plan = {"tag": tag, "prompt_hash": prompt_hash(), "index_hash": "9c6962076c81", "model": MODEL, "items": plan_items,
            "worst_case": worst, "price_source": api_cost.PRICES[MODEL]["source"]}
    (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in plan.items() if k != "items"}, ensure_ascii=False, indent=1), "\n요청", len(plan_items))
    return tag


def parse(resp: dict) -> tuple[dict | None, dict]:
    usage = resp.get("usage") or {}
    if resp.get("status") not in (None, "completed"):
        return None, usage
    text = "".join(c.get("text", "") for o in resp.get("output", []) if o.get("type") == "message"
                   for c in o.get("content", []) if c.get("type") == "output_text")
    try:
        return json.loads(text), usage
    except json.JSONDecodeError:
        return None, usage


def check(q: dict, it: dict, lines: list[str], org: str) -> tuple[str | None, int | None]:
    if q["skip"]:
        return "모델이 건너뜀: " + q["reason"], None
    ev = TW.norm(q["evidence"])
    hit = [j for j, x in enumerate(lines) if TW.norm(x) == ev]
    if not hit:
        return "근거가 현재 판 줄과 글자 불일치", None
    if q["old_key"].strip() and TW.norm(q["old_key"]) in ev:
        return "옛 값 문구가 근거 줄에 있음", hit[0]
    if re.sub(r"[()（）주\s]", "", org)[:4] not in TW.norm(q["question"]):
        return "기관 이름 없음", hit[0]
    if STALE.search(q["answer"]):
        return "답에 옛 판을 알아야 하는 말", hit[0]
    ov = RD.overlap(q["question"], lines[hit[0]])
    if ov > RD.RULE["max_overlap"]:
        return f"겹침 {ov:.2f}", hit[0]
    return None, hit[0]


def smoke(tag: str, cap: float, approval: str) -> None:
    out = OUT / tag
    line = json.loads((out / "batch_input.jsonl").read_text(encoding="utf-8").splitlines()[0])
    worst = api_cost.worst_case_usd(MODEL, "standard", [json.dumps(line["body"], ensure_ascii=False)], MAX_OUTPUT_TOKENS)
    api_cost.check_budget(worst["usd_upper"], cap, LEDGER, approval)
    resp = SQ.client().responses.create(**line["body"]).model_dump()
    q, u = parse(resp)
    cost = api_cost.usd(MODEL, "standard", u.get("input_tokens", 0), u.get("output_tokens", 0))
    api_cost.record(LEDGER, {"date": time.strftime("%Y-%m-%d %H:%M"), "approval": approval, "purpose": f"개정 추적 합성 형식 확인 1건({tag})",
                             "mode": "standard", "requests": 1, "usd_upper": worst["usd_upper"], "input_tokens": u.get("input_tokens", 0),
                             "output_tokens": u.get("output_tokens", 0), "usd_actual": round(cost, 6)})
    (out / "smoke.json").write_text(json.dumps({"custom_id": line["custom_id"], "result": q, "usage": u, "status": resp.get("status")},
                                               ensure_ascii=False, indent=1), encoding="utf-8")
    print("형식", "정상" if q is not None else "실패", "| 상태", resp.get("status"), "| 토큰", u.get("input_tokens"), u.get("output_tokens"),
          "| 비용 $", round(cost, 5))


def submit(tag: str, cap: float, approval: str) -> None:
    out = OUT / tag
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    if (out / "batch.json").exists():
        raise SystemExit("이미 제출함")
    left = api_cost.check_budget(plan["worst_case"]["batch"]["usd_upper"], cap, LEDGER, approval)
    c = SQ.client()
    f = c.files.create(file=(out / "batch_input.jsonl").open("rb"), purpose="batch")
    b = c.batches.create(input_file_id=f.id, endpoint="/v1/responses", completion_window="24h", metadata={"tag": tag, "approval": approval})
    (out / "batch.json").write_text(json.dumps({"batch_id": b.id, "input_file_id": f.id, "submitted": time.strftime("%Y-%m-%d %H:%M"),
                                                "approval": approval, "cap": cap, "left_before": left}, indent=1), encoding="utf-8")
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
    I, T, L = RD.items(), RD.titles(), TW.doc_lines()
    P = {p["rid"]: p for p in plan["items"]}
    tin = tout = 0
    cands = []
    for line in raw.splitlines():
        r = json.loads(line)
        resp = (r.get("response") or {}).get("body") or {}
        q, u = parse(resp)
        tin += u.get("input_tokens", 0); tout += u.get("output_tokens", 0)
        p = P[r["custom_id"]]
        if q is None:
            cands.append({"rid": r["custom_id"], "drop": "응답 형식 오류"}); continue
        lines = L[p["doc"]]
        why, hit = check(q, I[p["rid"]], lines[p["line0"]:p["line0"] + p["n_lines"]], T[p["doc"]][0])
        cands.append({"rid": p["rid"], "doc": p["doc"], "line": None if hit is None else p["line0"] + hit, "q": q["question"],
                      "answer": q["answer"], "old_value": q["old_value"], "old_key": q["old_key"], "drop": why, "skip_reason": q["reason"]})
    cost = api_cost.usd(MODEL, "batch", tin, tout)
    api_cost.record(LEDGER, {"date": time.strftime("%Y-%m-%d %H:%M"), "approval": info["approval"], "purpose": f"개정 추적 합성 {len(cands)}건({tag})",
                             "mode": "batch", "requests": len(cands), "usd_upper": plan["worst_case"]["batch"]["usd_upper"],
                             "input_tokens": tin, "output_tokens": tout, "usd_actual": round(cost, 6)})
    (out / "candidates.json").write_text(json.dumps(cands, ensure_ascii=False, indent=1), encoding="utf-8")
    ok = [x for x in cands if not x["drop"]]
    print(f"후보 {len(cands)} | 통과 {len(ok)} | 비용 $ {cost:.4f}")
    for x in cands:
        print(x["rid"], "OK" if not x["drop"] else x["drop"])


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
