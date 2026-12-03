"""합성 후보에서 220개 고르기 + 어휘 겹침 상위 20% AI 재작성(R-059, R-066).

    .venv/bin/python scripts/synth_select.py select  TAG                                  # selected.jsonl(220) + 겹침 점수·재작성 대상 표시
    .venv/bin/python scripts/synth_select.py rw-prepare TAG                               # 재작성 배치 입력 + 최악 비용(호출 없음)
    .venv/bin/python scripts/synth_select.py rw-submit  TAG --cap N --approval R-0xx      # 배치 제출
    .venv/bin/python scripts/synth_select.py rw-fetch   TAG                               # 결과 반영 → selected_rw.jsonl

고르는 규칙(결과를 보기 전 고정): 자동 검사 통과 후보만. 종류별 몫 표 QUOTA['table']·무답·사실, 문서당 최대 2개.
1차로 문서마다 1개씩(무답→표→사실 순), 2차로 몫이 남은 종류를 같은 순서로 채운다. 각 종류 안 순서는 TAG로 시드한 난수.
몫: 최종 300문항(사람 80 포함) 기준 표 >= 25%·무답 약 10%가 되도록 합성에서 표 70·무답 24·사실 126.
겹침 점수: 공백을 뺀 질문 글자 2-gram 중 근거에 있는 비율. 답이 있는 질문만 계산하고, 220개의 20%(44개)를 점수 높은 순으로 재작성.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import importlib.util
import json
import random
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("sq", ROOT / "scripts" / "synth_questions.py")
sq = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(sq)
api_cost = sq.api_cost

QUOTA = {"unanswerable": 24, "table": 70, "fact": 126}
ORDER = ["unanswerable", "table", "fact"]
PER_DOC = 2
RW_SHARE = 0.20
RW_MAX_OUTPUT_TOKENS = 1000

RW_SYSTEM = """공공기관 내부 규정 검색 평가 질문을 고쳐 씁니다. [원래 질문]이 [근거]의 낱말을 너무 많이 그대로 씁니다.
직원이 실제로 칠 법한 다른 말(일상어·동의어·다른 어순)로 바꿔 쓰세요.
- 묻는 내용과 정답은 그대로여야 합니다. [정답]이 여전히 이 질문의 답이어야 합니다.
- 기관명은 그대로 둡니다. 숫자·직급·금액 같은 조건은 빠뜨리지 않습니다(정답을 바꾸는 단서이므로).
- 근거의 핵심 명사를 될 수 있는 한 다른 말로 바꾸되, 뜻이 모호해지면 그 낱말은 남겨도 됩니다.
- 한국어 한 문장."""
RW_SCHEMA = {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"], "additionalProperties": False}


def bigrams(s: str) -> set[str]:
    s = re.sub(r"\s+", "", s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


def overlap(q: str, ev: str) -> float:
    b = bigrams(q)
    return round(len(b & bigrams(ev)) / max(1, len(b)), 4)


def select(cands: list[dict], seed: str) -> list[dict]:
    ok = [c for c in cands if not c["reject"]]
    pools = {t: [c for c in ok if c["qtype"] == t] for t in ORDER}
    for t in ORDER:
        random.Random(f"{seed}:{t}").shuffle(pools[t])
    picked, per_doc, used = [], collections.Counter(), set()
    for rnd in range(PER_DOC):
        for t in ORDER:
            for c in pools[t]:
                if sum(x["qtype"] == t for x in picked) >= QUOTA[t]:
                    break
                if c["cand_id"] not in used and per_doc[c["doc_id"]] == rnd:
                    picked.append(c); used.add(c["cand_id"]); per_doc[c["doc_id"]] += 1
    for c in picked:
        c["overlap"] = overlap(c["question"], c["evidence"]) if c["qtype"] != "unanswerable" else None
    n_rw = round(len(picked) * RW_SHARE)
    ranked = sorted((c for c in picked if c["overlap"] is not None), key=lambda c: (-c["overlap"], c["cand_id"]))
    top = {c["cand_id"] for c in ranked[:n_rw]}
    for c in picked:
        c["rewrite"] = c["cand_id"] in top
    return picked


def d(tag: str) -> Path:
    return sq.OUT / tag


def cmd_select(tag: str) -> None:
    cands = [json.loads(l) for l in (d(tag) / "candidates.jsonl").read_text(encoding="utf-8").splitlines()]
    s = select(cands, tag)
    (d(tag) / "selected.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in s) + "\n", encoding="utf-8")
    cnt = collections.Counter(x["qtype"] for x in s)
    rw = [x["overlap"] for x in s if x["rewrite"]]
    print("선택", len(s), dict(cnt), "| 문서", len({x["doc_id"] for x in s}), "| 재작성", len(rw), "| 겹침 경계", min(rw))


def rw_body(c: dict) -> dict:
    user = f"[원래 질문]\n{c['question']}\n\n[근거]\n{c['evidence']}\n\n[정답]\n{c['answer']}"
    return {"model": sq.MODEL, "max_output_tokens": RW_MAX_OUTPUT_TOKENS, "reasoning": {"effort": sq.REASONING_EFFORT},
            "input": [{"role": "system", "content": RW_SYSTEM}, {"role": "user", "content": user}],
            "text": {"format": {"type": "json_schema", "name": "rewrite", "strict": True, "schema": RW_SCHEMA}}}


def rw_prepare(tag: str) -> None:
    s = [json.loads(l) for l in (d(tag) / "selected.jsonl").read_text(encoding="utf-8").splitlines()]
    lines = [{"custom_id": c["cand_id"], "method": "POST", "url": "/v1/responses", "body": rw_body(c)} for c in s if c["rewrite"]]
    (d(tag) / "rw_input.jsonl").write_text("\n".join(json.dumps(l, ensure_ascii=False) for l in lines) + "\n", encoding="utf-8")
    worst = api_cost.worst_case_usd(sq.MODEL, "batch", [json.dumps(l["body"], ensure_ascii=False) for l in lines], RW_MAX_OUTPUT_TOKENS)
    ph = hashlib.sha256((RW_SYSTEM + json.dumps(RW_SCHEMA, sort_keys=True)).encode()).hexdigest()[:12]
    (d(tag) / "rw_plan.json").write_text(json.dumps({"rw_prompt_hash": ph, "worst_case": worst}, indent=1), encoding="utf-8")
    print("재작성 요청", len(lines), "| 프롬프트", ph, "| 최악 비용", worst)


def rw_submit(tag: str, cap: float, approval: str) -> None:
    if (d(tag) / "rw_batch.json").exists():
        raise SystemExit("이미 제출함")
    plan = json.loads((d(tag) / "rw_plan.json").read_text(encoding="utf-8"))
    left = api_cost.check_budget(plan["worst_case"]["usd_upper"], cap, sq.LEDGER, approval)
    c = sq.client()
    f = c.files.create(file=(d(tag) / "rw_input.jsonl").open("rb"), purpose="batch")
    b = c.batches.create(input_file_id=f.id, endpoint="/v1/responses", completion_window="24h", metadata={"tag": tag, "approval": approval})
    (d(tag) / "rw_batch.json").write_text(json.dumps({"batch_id": b.id, "approval": approval, "cap": cap, "left_before": left,
                                                     "submitted": time.strftime("%Y-%m-%d %H:%M")}, indent=1), encoding="utf-8")
    print("제출", b.id, "| 최악 비용 $", plan["worst_case"]["usd_upper"], "| 남은 예산 $", left)


def rw_fetch(tag: str) -> None:
    info = json.loads((d(tag) / "rw_batch.json").read_text(encoding="utf-8"))
    c = sq.client()
    b = c.batches.retrieve(info["batch_id"])
    print("상태", b.status, "| 요청", b.request_counts)
    if b.status != "completed" or (d(tag) / "selected_rw.jsonl").exists():
        return
    raw = c.files.content(b.output_file_id).text
    (d(tag) / "rw_output.jsonl").write_text(raw, encoding="utf-8")
    new, tin, tout = {}, 0, 0
    for line in raw.splitlines():
        r = json.loads(line)
        body = (r.get("response") or {}).get("body") or {}
        u = body.get("usage") or {}
        tin += u.get("input_tokens", 0); tout += u.get("output_tokens", 0)
        text = "".join(x.get("text", "") for o in body.get("output", []) if o.get("type") == "message" for x in o.get("content", [])
                       if x.get("type") == "output_text")
        try:
            new[r["custom_id"]] = json.loads(text)["question"].strip()
        except (json.JSONDecodeError, KeyError, TypeError):
            pass
    s = [json.loads(l) for l in (d(tag) / "selected.jsonl").read_text(encoding="utf-8").splitlines()]
    for x in s:
        if x["rewrite"] and x["cand_id"] in new:
            x["question_orig"], x["question"] = x["question"], new[x["cand_id"]]
            x["overlap_orig"], x["overlap"] = x["overlap"], overlap(x["question"], x["evidence"])
    (d(tag) / "selected_rw.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in s) + "\n", encoding="utf-8")
    plan = json.loads((d(tag) / "rw_plan.json").read_text(encoding="utf-8"))
    cost = api_cost.usd(sq.MODEL, "batch", tin, tout)
    api_cost.record(sq.LEDGER, {"date": time.strftime("%Y-%m-%d %H:%M"), "approval": info["approval"], "purpose": f"합성 질문 겹침 재작성({tag})",
                                "mode": "batch", "requests": len(raw.splitlines()), "usd_upper": plan["worst_case"]["usd_upper"],
                                "input_tokens": tin, "output_tokens": tout, "usd_actual": round(cost, 6), "batch_id": info["batch_id"],
                                "unparsed": sum(x["rewrite"] for x in s) - len(new)})
    done = [x for x in s if "question_orig" in x]
    print("재작성 반영", len(done), "| 겹침 평균", round(sum(x["overlap_orig"] for x in done) / len(done), 3), "→",
          round(sum(x["overlap"] for x in done) / len(done), 3), "| 토큰", tin, tout, "| 실제 비용 $", round(cost, 4))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["select", "rw-prepare", "rw-submit", "rw-fetch"])
    ap.add_argument("tag")
    ap.add_argument("--cap", type=float)
    ap.add_argument("--approval")
    a = ap.parse_args()
    if a.cmd == "select":
        cmd_select(a.tag)
    elif a.cmd == "rw-prepare":
        rw_prepare(a.tag)
    elif a.cmd == "rw-submit":
        if a.cap is None or not a.approval:
            raise SystemExit("--cap과 --approval이 필요함")
        rw_submit(a.tag, a.cap, a.approval)
    else:
        rw_fetch(a.tag)
