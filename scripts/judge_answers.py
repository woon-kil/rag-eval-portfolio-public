"""생성 모델 선정 채점(R-053). 맥북에서 실행(OpenAI 키는 .env, 출력하지 않음).

    .venv/bin/python scripts/judge_answers.py prepare A_DIR B_DIR      # 배치 입력 만들기 + 최악 비용 계산(호출 없음)
    .venv/bin/python scripts/judge_answers.py smoke   TAG --cap 3 --approval R-051   # 단건 1회(형식 확인, 표준 요금)
    .venv/bin/python scripts/judge_answers.py submit  TAG --cap 3 --approval R-051   # 배치 제출(상한 검사 후)
    .venv/bin/python scripts/judge_answers.py fetch   TAG                            # 상태 확인, 끝났으면 결과·실제 비용 기록
    .venv/bin/python scripts/judge_answers.py report  TAG                            # 모델별 점수·쌍대 부트스트랩

A_DIR·B_DIR: results/gen/<run_hash> (answers.jsonl·meta.json). 채점 대상은 split의 judge 30문항.
결과: results/judge/<TAG>/ (커밋 안 함), 지출: plan/evidence/api_spend.jsonl (커밋)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ragkit import api_cost, indexer  # noqa: E402
from ragkit import judge as J  # noqa: E402
from ragkit.evalset import load_evalset  # noqa: E402
from ragkit.generation import build_context  # noqa: E402
from ragkit.metrics import RetrievedChunk, paired_bootstrap_ci  # noqa: E402

LEDGER = ROOT / "plan" / "evidence" / "api_spend.jsonl"
OUT = ROOT / "results" / "judge"
SPLIT = ROOT / "data" / "evalset" / "human_v0_split.json"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def contexts(rows: list[dict]) -> dict[str, str]:
    chunks = {r["chunk_id"]: r for r in map(json.loads, (ROOT / "data/index/a04a7ff6011c/chunks.jsonl").read_text(encoding="utf-8").splitlines())}
    titles = {r["doc_id"]: f"{r['org']} {r['title']}" for r in indexer.manifest_rows()}
    return {r["q_id"]: build_context([RetrievedChunk(c, chunks[c]["doc_id"], chunks[c]["text"]) for c in r["context_chunk_ids"]],
                                     titles, 10**9)[0] for r in rows}


def prepare(dirs: list[Path]) -> str:
    split = json.loads(SPLIT.read_text(encoding="utf-8"))
    items = {i.q_id: i for i in load_evalset(ROOT / "data/evalset/human_v0.jsonl")}
    metas, lines = [], []
    for d in dirs:
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        rows = [r for r in map(json.loads, (d / "answers.jsonl").read_text(encoding="utf-8").splitlines()) if r["q_id"] in split["judge"]]
        ctx = contexts(rows)
        for r in rows:
            i = items[r["q_id"]]
            text = J.user_text(i.question, i.answer, i.evidence, ctx[r["q_id"]], r["answer"])
            lines.append({"custom_id": f"{meta['run_hash']}:{r['q_id']}", "method": "POST", "url": "/v1/responses",
                          "body": J.request_body(text)})
        metas.append({"dir": str(d.relative_to(ROOT)), "run_hash": meta["run_hash"], "model": meta["model"],
                      "answers_sha256": sha(d / "answers.jsonl"), "n": len(rows)})
    tag = hashlib.sha256((J.rubric_hash() + "".join(m["answers_sha256"] for m in metas)).encode()).hexdigest()[:12]
    random.Random(tag).shuffle(lines)          # 순서로 모델이 드러나지 않게
    out = OUT / tag
    out.mkdir(parents=True, exist_ok=True)
    (out / "batch_input.jsonl").write_text("\n".join(json.dumps(l, ensure_ascii=False) for l in lines) + "\n", encoding="utf-8")
    texts = [json.dumps(l["body"], ensure_ascii=False) for l in lines]
    worst = {m: api_cost.worst_case_usd(J.JUDGE_MODEL, m, texts, J.MAX_OUTPUT_TOKENS) for m in ("batch", "standard")}
    plan = {"tag": tag, "rubric_hash": J.rubric_hash(), "judge_model": J.JUDGE_MODEL, "runs": metas,
            "split_sha256": sha(SPLIT), "worst_case": worst, "price_source": api_cost.PRICES[J.JUDGE_MODEL]["source"]}
    (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(plan, ensure_ascii=False, indent=1))
    return tag


def client():
    from openai import OpenAI
    env = ROOT / ".env"
    for line in env.read_text(encoding="utf-8").splitlines():
        if line.startswith("OPENAI_API_KEY="):
            os.environ.setdefault("OPENAI_API_KEY", line.split("=", 1)[1].strip().strip('"').strip("'"))
    return OpenAI()


def smoke(tag: str, cap: float, approval: str) -> None:
    out = OUT / tag
    line = json.loads((out / "batch_input.jsonl").read_text(encoding="utf-8").splitlines()[0])
    worst = api_cost.worst_case_usd(J.JUDGE_MODEL, "standard", [json.dumps(line["body"], ensure_ascii=False)], J.MAX_OUTPUT_TOKENS)
    api_cost.check_budget(worst["usd_upper"], cap, LEDGER, approval)
    resp = client().responses.create(**line["body"]).model_dump()
    g, u = J.parse_output(resp)
    cost = api_cost.usd(J.JUDGE_MODEL, "standard", u.get("input_tokens", 0), u.get("output_tokens", 0))
    api_cost.record(LEDGER, {"date": time.strftime("%Y-%m-%d %H:%M"), "approval": approval, "purpose": f"채점 형식 확인 1건({tag})",
                             "mode": "standard", "requests": 1, "usd_upper": worst["usd_upper"], "input_tokens": u.get("input_tokens", 0),
                             "output_tokens": u.get("output_tokens", 0), "usd_actual": round(cost, 6)})
    (out / "smoke.json").write_text(json.dumps({"custom_id": line["custom_id"], "parsed_ok": g is not None, "usage": u,
                                                "status": resp.get("status")}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("형식", "정상" if g else "실패", "| 상태", resp.get("status"), "| 토큰", u.get("input_tokens"), u.get("output_tokens"),
          "| 비용 $", round(cost, 5))   # 판정 내용은 출력하지 않음(전체 채점 전)


def submit(tag: str, cap: float, approval: str) -> None:
    out = OUT / tag
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    if (out / "batch.json").exists():
        raise SystemExit("이미 제출함")
    left = api_cost.check_budget(plan["worst_case"]["batch"]["usd_upper"], cap, LEDGER, approval)
    c = client()
    f = c.files.create(file=(out / "batch_input.jsonl").open("rb"), purpose="batch")
    b = c.batches.create(input_file_id=f.id, endpoint="/v1/responses", completion_window="24h",
                         metadata={"tag": tag, "approval": approval})
    (out / "batch.json").write_text(json.dumps({"batch_id": b.id, "input_file_id": f.id, "submitted": time.strftime("%Y-%m-%d %H:%M"),
                                                "approval": approval, "cap": cap, "left_before": left}, indent=1), encoding="utf-8")
    print("제출", b.id, "| 최악 비용 $", plan["worst_case"]["batch"]["usd_upper"], "| 남은 예산 $", left)


def fetch(tag: str) -> None:
    out = OUT / tag
    info = json.loads((out / "batch.json").read_text(encoding="utf-8"))
    c = client()
    b = c.batches.retrieve(info["batch_id"])
    print("상태", b.status, "| 요청", b.request_counts)
    if b.status != "completed" or (out / "judgments.jsonl").exists():
        return
    raw = c.files.content(b.output_file_id).text
    (out / "batch_output.jsonl").write_text(raw, encoding="utf-8")
    rows, tin, tout, bad = [], 0, 0, 0
    for line in raw.splitlines():
        r = json.loads(line)
        body = (r.get("response") or {}).get("body") or {}
        g, u = J.parse_output(body)
        tin += u.get("input_tokens", 0); tout += u.get("output_tokens", 0)
        run_hash, q_id = r["custom_id"].split(":")
        bad += g is None
        rows.append({"run_hash": run_hash, "q_id": q_id, "grade": g, "usage": u, "error": r.get("error")})
    (out / "judgments.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")
    cost = api_cost.usd(J.JUDGE_MODEL, "batch", tin, tout)
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    api_cost.record(LEDGER, {"date": time.strftime("%Y-%m-%d %H:%M"), "approval": info["approval"], "purpose": f"생성 모델 선정 채점({tag})",
                             "mode": "batch", "requests": len(rows), "usd_upper": plan["worst_case"]["batch"]["usd_upper"],
                             "input_tokens": tin, "output_tokens": tout, "usd_actual": round(cost, 6), "batch_id": info["batch_id"],
                             "unparsed": bad})
    print("결과", len(rows), "건, 파싱 실패", bad, "| 토큰", tin, tout, "| 실제 비용 $", round(cost, 4))


def report(tag: str) -> dict:
    out = OUT / tag
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    J_rows = [json.loads(l) for l in (out / "judgments.jsonl").read_text(encoding="utf-8").splitlines()]
    by = {}
    for r in J_rows:
        by.setdefault(r["run_hash"], {})[r["q_id"]] = r["grade"]
    qtype = {i.q_id: i.qtype for i in load_evalset(ROOT / "data/evalset/human_v0.jsonl")}
    res = {"tag": tag, "rubric_hash": plan["rubric_hash"], "models": {}}
    qids = sorted(set.intersection(*(set(v) for v in by.values())))
    for m in plan["runs"]:
        g = by[m["run_hash"]]
        ok = [q for q in qids if g[q] is not None]
        ans = [json.loads(l) for l in (ROOT / m["dir"] / "answers.jsonl").read_text(encoding="utf-8").splitlines()]
        lat = sorted(a["total_ms"] for a in ans)
        res["models"][m["model"]] = {
            "n": len(qids), "unparsed": len(qids) - len(ok),
            "score_mean": round(sum(J.SCORE[g[q]["correctness"]] for q in ok) / max(1, len(ok)), 4),
            "counts": {k: sum(g[q]["correctness"] == k for q in ok) for k in J.SCORE},
            "grounded_rate": round(sum(g[q]["grounded"] for q in ok) / max(1, len(ok)), 4),
            "by_qtype": {t: round(sum(J.SCORE[g[q]["correctness"]] for q in ok if qtype[q] == t) / max(1, sum(qtype[q] == t for q in ok)), 3)
                         for t in ("table", "fact", "unanswerable")},
            "gen_ms_p50": lat[len(lat) // 2], "gen_ms_p95": lat[min(len(lat) - 1, int(round(0.95 * (len(lat) - 1))))]}
    if len(plan["runs"]) == 2:
        a, b = (by[m["run_hash"]] for m in plan["runs"])
        both = [q for q in qids if a[q] is not None and b[q] is not None]
        ci = paired_bootstrap_ci([J.SCORE[a[q]["correctness"]] for q in both], [J.SCORE[b[q]["correctness"]] for q in both], seed=0)
        res["diff_second_minus_first"] = {"first": plan["runs"][0]["model"], "second": plan["runs"][1]["model"], "n": len(both),
                                          "mean": round(ci.mean, 4), "ci95": [round(ci.low, 4), round(ci.high, 4)], "excludes_zero": ci.excludes_zero()}
    (out / "report.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["prepare", "smoke", "submit", "fetch", "report"])
    ap.add_argument("args", nargs="+")
    ap.add_argument("--cap", type=float)
    ap.add_argument("--approval")
    a = ap.parse_args()
    if a.cmd == "prepare":
        prepare([ROOT / x if not Path(x).is_absolute() else Path(x) for x in a.args])
    elif a.cmd in ("smoke", "submit"):
        if a.cap is None or not a.approval:
            raise SystemExit("--cap과 --approval(요청 대장 번호)이 필요함")
        (smoke if a.cmd == "smoke" else submit)(a.args[0], a.cap, a.approval)
    elif a.cmd == "fetch":
        fetch(a.args[0])
    else:
        report(a.args[0])
