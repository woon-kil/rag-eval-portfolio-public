"""정적 결과 페이지 데이터 만들기(R-095): site/report/data.json (커밋하지 않음 — 문서 발췌 포함).

    .venv/bin/python scripts/build_report.py

숫자는 모두 결과 파일에서 읽는다(손으로 옮겨 적지 않음): 검색 run의 summary.json, 생성 채점 judgments.jsonl,
지연 meta.json, 실패 분류 최종값. 각 값 옆에 출처 run·파일을 함께 넣는다.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "results"
OUT = ROOT / "site" / "report" / "data.json"
SCORE = {"correct": 1.0, "partial": 0.5, "incorrect": 0.0}

STEPS = [  # (이름, 설명, run, 직전 비교 run)
    ("E0", "구조 보존 파싱 + 고정 500자 청킹 + bge-m3 벡터", "cb4510b1dee0", None),
    ("E2", "구조 청킹 800자 + 머리글 [기관 규정명 > 장 > 조]", "d7b150f33aec", "cb4510b1dee0"),
    ("E3", "+ Kiwi BM25, 벡터와 RRF로 합침", "9195a1038434", "d7b150f33aec"),
    ("E4", "+ Cross-Encoder 리랭크(bge-reranker-v2-m3, 상위 20→5)", "a4cbf0f4fa88", "9195a1038434"),
]
CONTROLS = [  # 효과 분해·참고 행
    ("단순 추출(표 구조 제거)", "a434ae4a217e", "E0 대비. 원판정 값 — 근거도 평탄화하면 0.603(차이 없음)"),
    ("고정 800/80, 머리글 없음", "84f87ecea229", "청크 길이만 늘림"),
    ("구조 500, 머리글 없음", "76112217789a", "구조 경계만"),
    ("구조 800, 머리글 없음", "a1fe23e4a982", "E2에서 머리글만 뺌 → 머리글 효과 +0.259"),
    ("KURE-v1 벡터만", "75abdd8cb2be", "E2에서 임베딩만 교체: +0.069"),
    ("KURE-v1 전체(E4 구성)", "0e5b36b693db", "E4에서 임베딩만 교체: −0.006(차이 없음)"),
]
JUDGE = {"gold": "51ac569698ea", "e0": "33de35c82646", "e4": "047813af4b45"}


def jl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def summ(run: str) -> dict:
    s = json.loads((R / f"{run}_dev" / "summary.json").read_text(encoding="utf-8"))
    m = s["metrics"]
    rows = jl(R / f"{run}_dev" / "retrieval.jsonl")
    r10 = sum(1 for r in rows if r["rank"] is not None and r["rank"] <= 10) / len(rows)
    return {"run": run, "name": s["name"], "n": m["n"], "r5": m["hit@5"]["mean"], "r5ci": m["hit@5"]["ci95"],
            "mrr": m["rr@10"]["mean"], "r10": round(r10, 4), "human": m["hit@5_human"]["mean"], "synth": m["hit@5_synthetic"]["mean"]}


def paired(a: dict, b: dict, ids: list[str], seed: str) -> list[float]:
    d = [b[q] - a[q] for q in ids]
    rng = random.Random(seed)
    bs = sorted(sum(d[rng.randrange(len(d))] for _ in d) / len(d) for _ in range(10000))
    return [round(sum(d) / len(d), 3), round(bs[250], 3), round(bs[9749], 3)]


def main() -> None:
    items = {r["q_id"]: r for r in jl(ROOT / "data" / "evalset" / "evalset_v1.jsonl") if r["split"] == "dev"}
    steps = []
    for name, desc, run, prev in STEPS:
        s = summ(run) | {"step": name, "desc": desc}
        if prev:
            a = {r["q_id"]: r["hit@5"] for r in jl(R / f"{prev}_dev" / "retrieval.jsonl")}
            b = {r["q_id"]: r["hit@5"] for r in jl(R / f"{run}_dev" / "retrieval.jsonl")}
            s["delta"] = paired(a, b, sorted(a), f"report-{run}")
        steps.append(s)
    controls = [summ(run) | {"label": lab, "note": note} for lab, run, note in CONTROLS]

    grades = {m: {r["q_id"]: r["grade"] for r in jl(R / "gen" / "judge" / t / "judgments.jsonl")} for m, t in JUDGE.items()}
    gen = {}
    for m, g in grades.items():
        v = list(g.values())
        ans = [q for q in g if items[q]["qtype"] != "unanswerable"]
        gen[m] = {"judge_tag": JUDGE[m], "n": len(v), "score": round(sum(SCORE[x["correctness"]] for x in v) / len(v), 3),
                  "correct": round(sum(x["correctness"] == "correct" for x in v) / len(v), 3),
                  "grounded": round(sum(bool(x["grounded"]) for x in v) / len(v), 3),
                  "score_answerable": round(sum(SCORE[g[q]["correctness"]] for q in ans) / len(ans), 3)}
    sc = {m: {q: SCORE[x["correctness"]] for q, x in g.items()} for m, g in grades.items()}
    gen["e4_minus_e0"] = paired(sc["e0"], sc["e4"], sorted(sc["e0"]), "report-gen")
    gold_check = json.loads((ROOT / "plan" / "evidence" / "P3_gold_check.json").read_text(encoding="utf-8"))
    lat = {k: json.loads((R / "latency" / f"{k}.meta.json").read_text(encoding="utf-8"))["summary"] for k in ("a4cbf0f4fa88", "d20e4106838e")}

    final = json.loads((ROOT / "plan" / "evidence" / "P3_failure_final.json").read_text(encoding="utf-8"))["final"]
    auto = {r["q_id"]: r["cat"] for r in json.loads((ROOT / "plan" / "evidence" / "P3_failures.json").read_text(encoding="utf-8"))["rows"]}
    rank = {k: {r["q_id"]: r["rank"] for r in jl(R / f"{run}_dev" / "retrieval.jsonl")} for k, run in (("e0", "cb4510b1dee0"), ("e4", "a4cbf0f4fa88"))}
    ans = {m: {r["q_id"]: r for r in jl(R / "gen" / m / "answers.jsonl")} for m in ("e0", "e4")}
    qs = []
    for q in sorted(items):
        it = items[q]
        rec = {"id": q, "src": it["source"], "qt": it["qtype"], "q": it["question"], "ref": it["answer"], "ev": it["evidence"] or "",
               "cat": final.get(q, auto[q]), "checked": q in final}
        for m in ("e0", "e4"):
            g = grades[m][q]
            rec[m] = {"a": ans[m][q]["answer"], "c": g["correctness"], "g": bool(g["grounded"]), "why": g["reason"], "rank": rank[m].get(q)}
        rec["e4"]["ctx"] = ans["e4"][q]["context"]
        qs.append(rec)
    data = {"steps": steps, "controls": controls, "gen": gen,
            "gold_check": {k: gold_check[k] for k in ("n", "kappa_binary", "table_llm_x_human", "missed_rate_ok_pool")},
            "latency": lat, "failures": {"llm": sum(v != "OK" for v in auto.values()),
                                         "human": dict(__import__("collections").Counter(final.get(q, auto[q]) for q in items))},
            "questions": qs}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(OUT, round(OUT.stat().st_size / 1e6, 2), "MB", len(qs), "문항")
    print(json.dumps({k: v for k, v in data.items() if k != "questions"}, ensure_ascii=False)[:1500])


if __name__ == "__main__":
    main()
