"""합성 질문 후보 생성(R-059). 맥북에서 실행(OpenAI 키는 .env, 출력하지 않음).

    .venv/bin/python scripts/synth_questions.py prepare                                # 발췌 고르기 + 배치 입력 + 최악 비용(호출 없음)
    .venv/bin/python scripts/synth_questions.py smoke  TAG --cap N --approval R-0xx    # 단건 1회(형식 확인, 표준 요금)
    .venv/bin/python scripts/synth_questions.py submit TAG --cap N --approval R-0xx    # 배치 제출(상한 검사 후)
    .venv/bin/python scripts/synth_questions.py fetch  TAG                             # 끝났으면 결과·실제 비용 기록, 자동 검사

규칙(호출 전에 고정, 프롬프트 해시로 남김):
- 출처: PII 마스킹된 색인(base.yaml의 index_hash) 청크를 문서별로 이어 붙인 전체 파싱 텍스트. 문서 199개 전부, 문서마다 요청 1개.
- 발췌: 문서 텍스트에서 연속 EXCERPT_CHARS자. 표가 있는 문서는 표 줄 하나를 시드 난수로 골라 그 줄이 들어가게 잡는다.
- 요청마다 질문 2개(발췌에 표가 있으면 표 질문 1개 + 사실 질문 1개, 없으면 사실 2개). 문서 순번이 UNANS_EVERY의 배수면
  무답 질문 1개를 더 요청한다(같은 기관·주제지만 발췌에 답이 없는 질문). 후보를 넉넉히 받아 자동 검사·사람 검수로 220개를 고른다.
- 근거(evidence)는 발췌 안의 글자 그대로 한 줄(표는 행 하나). fetch에서 발췌 원문과 글자 대조해 맞지 않으면 버린다.
결과: data/evalset/work/synth/<TAG>/ (청크 원문 포함, 커밋 안 함), 지출: plan/evidence/api_spend.jsonl (커밋)
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import random
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ragkit import api_cost, config, indexer  # noqa: E402

MODEL = "gpt-6.1-sol"
MAX_OUTPUT_TOKENS = 3000      # 추론 토큰 포함 상한(최악 비용 계산에 그대로 쓰임)
REASONING_EFFORT = "low"
EXCERPT_CHARS = 4000
UNANS_EVERY = 7
LEDGER = ROOT / "plan" / "evidence" / "api_spend.jsonl"
OUT = ROOT / "data" / "evalset" / "work" / "synth"
TABLE_LINE = re.compile(r"^\|.*\|\s*$")
MASK_TAG = re.compile(r"\[(?:주민번호|이메일|전화번호|이름|계좌번호)\]")

SYSTEM = """당신은 공공기관 내부 규정 검색 시스템의 평가 질문을 만드는 사람입니다.
[기관]·[규정명]·[발췌]만 보고 질문을 만드세요. 일반 상식이나 다른 기관 규정으로 보충하지 마세요.

공통 규칙
- 질문은 실제 직원이 검색창에 칠 법한 한국어 한 문장. 기관명을 질문에 넣는다(예: "국립공원공단에서 …").
- 발췌의 문장을 그대로 베끼지 말고 직원이 쓸 말로 바꿔 묻는다. 조문 번호("제5조")로 묻지 않는다.
- 답은 발췌만으로 하나로 정해져야 한다. 금액·기간·비율·횟수·대상·조건처럼 확인 가능한 내용을 묻는다.
- evidence는 답의 근거가 되는 발췌 속 한 줄을 글자 하나 바꾸지 않고 그대로 옮긴다(표 질문이면 표의 행 한 줄 전체).
- answer는 evidence에 있는 내용만으로 한두 문장. 단위가 표에 없으면 없다고 적는다.
- [전화번호]·[계좌번호]처럼 대괄호로 가려진 값은 묻지 않는다.

질문 종류
- "table": 발췌의 표(| 로 시작하는 줄) 안 값을 묻는다. 행과 열을 함께 짚어야 답이 나오는 질문이면 더 좋다.
- "fact": 표가 아닌 본문 문장으로 답하는 질문.
- "unanswerable": 같은 기관·같은 주제에 대해 직원이 물을 법하지만 발췌 어디에도 답이 없는 질문. answer는 "문서에 없음",
  evidence는 빈 문자열. 발췌 내용을 살짝 비틀어(다른 직급·다른 항목) 있는 것처럼 보이는 질문이 좋다.

요청한 종류와 개수대로만 만드세요."""

SCHEMA = {
    "type": "object",
    "properties": {"questions": {"type": "array", "items": {
        "type": "object",
        "properties": {"qtype": {"type": "string", "enum": ["table", "fact", "unanswerable"]},
                       "question": {"type": "string"}, "answer": {"type": "string"}, "evidence": {"type": "string"}},
        "required": ["qtype", "question", "answer", "evidence"], "additionalProperties": False}}},
    "required": ["questions"], "additionalProperties": False,
}


def prompt_hash() -> str:
    return hashlib.sha256((SYSTEM + json.dumps(SCHEMA, sort_keys=True) + MODEL + str(MAX_OUTPUT_TOKENS) + REASONING_EFFORT
                           + str(EXCERPT_CHARS) + str(UNANS_EVERY)).encode("utf-8")).hexdigest()[:12]


def doc_texts(index_hash: str) -> dict[str, str]:
    """청크를 겹침 구간에서 이어 문서 텍스트를 다시 만든다(청크 본문은 앞뒤 공백이 잘려 있어 오프셋만으론 못 잇는다).
    다음 청크 앞부분이 이어 붙인 텍스트 끝(겹침 범위)에 있으면 그 뒤만 붙이고, 없으면 줄바꿈 하나로 잇는다."""
    by = collections.defaultdict(list)
    for c in map(json.loads, (ROOT / "data/index" / index_hash / "chunks.jsonl").read_text(encoding="utf-8").splitlines()):
        by[c["doc_id"]].append(c)
    out = {}
    for d, cs in by.items():
        cs.sort(key=lambda c: c["ord"])
        text, prev_end = cs[0]["text"], cs[0]["meta"]["end"]
        for c in cs[1:]:
            body, ov = c["text"], max(0, prev_end - c["meta"]["start"])
            tail_from = max(0, len(text) - ov - 20)
            k = len(body)
            while k > 0:                       # body 앞 k글자가 텍스트 끝과 일치하는 가장 긴 k
                if ov and text.endswith(body[:k], tail_from):
                    break
                k = min(k - 1, ov + 20) if ov else 0
            text += body[k:] if k >= 10 else "\n" + body     # 10글자 미만 일치는 우연으로 보고 잇지 않음
            prev_end = c["meta"]["end"]
        out[d] = text
    return out


def excerpt(text: str, rng: random.Random) -> tuple[int, str]:
    if len(text) <= EXCERPT_CHARS:
        return 0, text
    lines, pos, table_pos = text.split("\n"), 0, []
    for ln in lines:
        if TABLE_LINE.match(ln) and not set(ln) <= set("|-: "):
            table_pos.append(pos)
        pos += len(ln) + 1
    anchor = rng.choice(table_pos) if table_pos else rng.randrange(len(text))
    start = max(0, min(anchor - EXCERPT_CHARS // 2, len(text) - EXCERPT_CHARS))
    nl = text.rfind("\n", 0, start + 1)          # 줄 경계에서 시작·끝
    start = nl + 1 if nl >= 0 and start - nl < 300 else start
    seg = text[start:start + EXCERPT_CHARS]
    cut = seg.rfind("\n")
    return start, seg[:cut] if cut > EXCERPT_CHARS * 0.8 else seg


def ask(seg: str, n_order: int) -> list[str]:
    kinds = ["table", "fact"] if any(TABLE_LINE.match(l) and not set(l) <= set("|-: ") for l in seg.split("\n")) else ["fact", "fact"]
    if n_order % UNANS_EVERY == 0:
        kinds.append("unanswerable")
    return kinds


def prepare() -> str:
    cfg = config.load_config(ROOT / "configs/base.yaml")
    h = config.index_hash(cfg)
    texts = doc_texts(h)
    titles = {r["doc_id"]: (r["org"], r["title"]) for r in indexer.manifest_rows()}
    seed = prompt_hash() + h
    lines, plan_docs = [], []
    for n, d in enumerate(sorted(texts), 1):
        rng = random.Random(f"{seed}:{d}")
        start, seg = excerpt(texts[d], rng)
        kinds = ask(seg, n)
        org, title = titles[d]
        user = (f"[기관]\n{org}\n\n[규정명]\n{title}\n\n[발췌]\n{seg}\n\n"
                f"[요청]\n다음 종류로 질문 {len(kinds)}개: {', '.join(kinds)}")
        body = {"model": MODEL, "max_output_tokens": MAX_OUTPUT_TOKENS, "reasoning": {"effort": REASONING_EFFORT},
                "input": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
                "text": {"format": {"type": "json_schema", "name": "questions", "strict": True, "schema": SCHEMA}}}
        lines.append({"custom_id": d, "method": "POST", "url": "/v1/responses", "body": body})
        plan_docs.append({"doc_id": d, "start": start, "chars": len(seg), "kinds": kinds,
                          "excerpt_sha256": hashlib.sha256(seg.encode()).hexdigest()})
    tag = hashlib.sha256(seed.encode()).hexdigest()[:12]
    out = OUT / tag
    out.mkdir(parents=True, exist_ok=True)
    (out / "batch_input.jsonl").write_text("\n".join(json.dumps(l, ensure_ascii=False) for l in lines) + "\n", encoding="utf-8")
    bodies = [json.dumps(l["body"], ensure_ascii=False) for l in lines]
    worst = {m: api_cost.worst_case_usd(MODEL, m, bodies, MAX_OUTPUT_TOKENS) for m in ("batch", "standard")}
    kinds = collections.Counter(k for p in plan_docs for k in p["kinds"])
    plan = {"tag": tag, "prompt_hash": prompt_hash(), "index_hash": h, "model": MODEL, "docs": len(plan_docs),
            "candidates_requested": dict(kinds), "worst_case": worst, "price_source": api_cost.PRICES[MODEL]["source"],
            "excerpts": plan_docs}
    (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in plan.items() if k != "excerpts"}, ensure_ascii=False, indent=1))
    return tag


def client():
    from openai import OpenAI
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.startswith("OPENAI_API_KEY="):
            os.environ.setdefault("OPENAI_API_KEY", line.split("=", 1)[1].strip().strip('"').strip("'"))
    return OpenAI()


def parse_output(resp: dict) -> tuple[list | None, dict]:
    usage = resp.get("usage") or {}
    if resp.get("status") not in (None, "completed"):
        return None, usage
    text = "".join(c.get("text", "") for o in resp.get("output", []) if o.get("type") == "message"
                   for c in o.get("content", []) if c.get("type") == "output_text")
    try:
        q = json.loads(text)["questions"]
    except (json.JSONDecodeError, TypeError, KeyError):
        return None, usage
    return q, usage


def check(q: dict, seg: str, kinds: list[str]) -> str | None:
    """자동 검사: 통과면 None, 아니면 버리는 이유."""
    if q["qtype"] not in kinds:
        return "요청하지 않은 종류"
    if not q["question"].strip():
        return "빈 질문"
    if q["qtype"] == "unanswerable":
        return None if not q["evidence"].strip() else "무답인데 근거 있음"
    ev = q["evidence"].strip()
    if not ev or ev not in seg:
        return "근거가 발췌와 글자 불일치"
    if MASK_TAG.search(ev):
        return "가려진 값 근거"
    if q["qtype"] == "table" and not ev.startswith("|"):
        return "표 질문인데 근거가 표 행 아님"
    return None


def smoke(tag: str, cap: float, approval: str) -> None:
    out = OUT / tag
    line = json.loads((out / "batch_input.jsonl").read_text(encoding="utf-8").splitlines()[0])
    worst = api_cost.worst_case_usd(MODEL, "standard", [json.dumps(line["body"], ensure_ascii=False)], MAX_OUTPUT_TOKENS)
    api_cost.check_budget(worst["usd_upper"], cap, LEDGER, approval)
    resp = client().responses.create(**line["body"]).model_dump()
    q, u = parse_output(resp)
    cost = api_cost.usd(MODEL, "standard", u.get("input_tokens", 0), u.get("output_tokens", 0))
    api_cost.record(LEDGER, {"date": time.strftime("%Y-%m-%d %H:%M"), "approval": approval, "purpose": f"합성 질문 형식 확인 1건({tag})",
                             "mode": "standard", "requests": 1, "usd_upper": worst["usd_upper"], "input_tokens": u.get("input_tokens", 0),
                             "output_tokens": u.get("output_tokens", 0), "usd_actual": round(cost, 6)})
    (out / "smoke.json").write_text(json.dumps({"custom_id": line["custom_id"], "questions": q, "usage": u, "status": resp.get("status")},
                                               ensure_ascii=False, indent=1), encoding="utf-8")
    print("형식", "정상" if q is not None else "실패", "| 상태", resp.get("status"), "| 질문", len(q or []),
          "| 토큰", u.get("input_tokens"), u.get("output_tokens"), "| 비용 $", round(cost, 5))


def submit(tag: str, cap: float, approval: str) -> None:
    out = OUT / tag
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    if (out / "batch.json").exists():
        raise SystemExit("이미 제출함")
    left = api_cost.check_budget(plan["worst_case"]["batch"]["usd_upper"], cap, LEDGER, approval)
    c = client()
    f = c.files.create(file=(out / "batch_input.jsonl").open("rb"), purpose="batch")
    b = c.batches.create(input_file_id=f.id, endpoint="/v1/responses", completion_window="24h", metadata={"tag": tag, "approval": approval})
    (out / "batch.json").write_text(json.dumps({"batch_id": b.id, "input_file_id": f.id, "submitted": time.strftime("%Y-%m-%d %H:%M"),
                                                "approval": approval, "cap": cap, "left_before": left}, indent=1), encoding="utf-8")
    print("제출", b.id, "| 최악 비용 $", plan["worst_case"]["batch"]["usd_upper"], "| 남은 예산 $", left)


def fetch(tag: str) -> None:
    out = OUT / tag
    info = json.loads((out / "batch.json").read_text(encoding="utf-8"))
    c = client()
    b = c.batches.retrieve(info["batch_id"])
    print("상태", b.status, "| 요청", b.request_counts)
    if b.status != "completed" or (out / "candidates.jsonl").exists():
        return
    raw = c.files.content(b.output_file_id).text
    (out / "batch_output.jsonl").write_text(raw, encoding="utf-8")
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    ex = {p["doc_id"]: p for p in plan["excerpts"]}
    segs = {}
    for l in map(json.loads, (out / "batch_input.jsonl").read_text(encoding="utf-8").splitlines()):
        segs[l["custom_id"]] = l["body"]["input"][1]["content"].split("[발췌]\n", 1)[1].rsplit("\n\n[요청]", 1)[0]
    rows, tin, tout, bad = [], 0, 0, 0
    for line in raw.splitlines():
        r = json.loads(line)
        qs, u = parse_output((r.get("response") or {}).get("body") or {})
        tin += u.get("input_tokens", 0); tout += u.get("output_tokens", 0)
        d = r["custom_id"]
        if qs is None:
            bad += 1
            continue
        for k, q in enumerate(qs):
            rows.append({"cand_id": f"{d}:{k}", "doc_id": d, **q, "reject": check(q, segs[d], ex[d]["kinds"])})
    (out / "candidates.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")
    cost = api_cost.usd(MODEL, "batch", tin, tout)
    api_cost.record(LEDGER, {"date": time.strftime("%Y-%m-%d %H:%M"), "approval": info["approval"], "purpose": f"합성 질문 후보 생성({tag})",
                             "mode": "batch", "requests": len(raw.splitlines()), "usd_upper": plan["worst_case"]["batch"]["usd_upper"],
                             "input_tokens": tin, "output_tokens": tout, "usd_actual": round(cost, 6), "batch_id": info["batch_id"],
                             "unparsed": bad})
    rej = collections.Counter(x["reject"] or "통과" for x in rows)
    print("후보", len(rows), "| 파싱 실패 요청", bad, "| 검사", dict(rej), "| 토큰", tin, tout, "| 실제 비용 $", round(cost, 4))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "smoke", "submit", "fetch"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--cap", type=float)
    ap.add_argument("--approval")
    a = ap.parse_args()
    if a.cmd == "prepare":
        prepare()
    elif a.cmd in ("smoke", "submit"):
        if a.cap is None or not a.approval:
            raise SystemExit("--cap과 --approval(요청 대장 번호)이 필요함")
        (smoke if a.cmd == "smoke" else submit)(a.args[0], a.cap, a.approval)
    else:
        fetch(a.args[0])
