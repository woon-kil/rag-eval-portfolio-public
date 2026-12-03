"""게이트 조건 (나): 정답 문맥 생성 답을 사람이 채점해 LLM 채점과 비교(R-088).

    .venv/bin/python scripts/gold_check.py pick      # 표본 36 → data/evalset/gold_check_sample.json (커밋)
    .venv/bin/python scripts/gold_check.py review    # 사람 채점 화면(LLM 판정·표본 그룹 안 보임, 순서 섞음)
    .venv/bin/python scripts/gold_check.py score <내려받은 gold_check_<TAG>.json>

규칙(사람 채점 전에 고정):
- 대상: 정답 문맥 답 174개(results/gen/gold, 채점 51ac569698ea).
- 표본: '비정답' 18 = LLM이 정확성 correct가 아니라고 본 16개 + correct지만 grounded false인 2개(전부),
  '정답' 18 = 나머지(LLM correct·grounded true) 156개에서 SEED로 섞어 앞 18개.
- 사람: P2와 같은 채점표(정확·부분·오답)·같은 정보(질문·참고 답·근거·시스템이 받은 발췌·시스템 답)로 판정. LLM 결과는 보지 않음.
- 보고: 이진(correct=1) κ와 3단계 일치, 그룹별로 'LLM이 너무 엄격(사람 정확인데 LLM 비정답)'과
  'LLM이 놓침(LLM 정확인데 사람 비정답 = 미묘한 오답 누락)' 건수. 놓침 비율은 156개 전체로 넓혀 추정(구간 함께).
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import importlib.util
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragkit import judge as J  # noqa: E402

TAG_JUDGE = "51ac569698ea"
ANSWERS = ROOT / "results" / "gen" / "gold" / "answers.jsonl"
JUDGED = ROOT / "results" / "gen" / "judge" / TAG_JUDGE / "judgments.jsonl"
EVALSET = ROOT / "data" / "evalset" / "evalset_v1.jsonl"
SAMPLE = ROOT / "data" / "evalset" / "gold_check_sample.json"
SEED = "gold-check-v1"
N_OK = 18
_spec = importlib.util.spec_from_file_location("kj", ROOT / "scripts" / "kappa_judge.py")
kj = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(kj)

TIP_OLD = kj.TEMPLATE[kj.TEMPLATE.index('<div class="tip">'):kj.TEMPLATE.index('</div>\n<div class="bar">')]
TIP_NEW = ('<div class="tip"><b>시스템 답</b>(파란 칸)을 참고 답·근거와 비교해 채점합니다. <b>정확</b>: 핵심(금액·기간·비율·대상·조건)이 맞고 빠진 게 없음'
           '(표현이 달라도 뜻이 같으면 정확). <b>부분</b>: 핵심 일부만 맞거나 질문이 요구한 조건이 빠짐, 또는 맞는 답과 틀린 내용이 섞임. '
           '<b>오답</b>: 핵심이 틀림(다른 숫자·다른 기관 내용), 또는 답이 있는데 \'문서에 없음\'처럼 거절.<br>'
           '이번 화면은 시스템이 <b>정답 문서의 정답 부분(청크 하나)</b>을 받고 답한 결과입니다. 발췌는 모두 질문한 기관의 문서입니다. '
           '미묘한 차이(조건 누락, 숫자 단위, 대상 범위)를 특히 봐 주세요. 단축키 1 정확 · 2 부분 · 3 오답 · ←/→.')


def items() -> dict:
    return {json.loads(l)["q_id"]: json.loads(l) for l in EVALSET.read_text(encoding="utf-8").splitlines() if l.strip()}


def llm() -> dict:
    return {r["q_id"]: r["grade"] for r in map(json.loads, JUDGED.read_text(encoding="utf-8").splitlines())}


def pick() -> dict:
    g = llm()
    flagged = sorted(q for q, x in g.items() if x["correctness"] != "correct" or not x["grounded"])
    ok = sorted(q for q in g if q not in flagged)
    rng = random.Random(SEED)
    rng.shuffle(ok)
    s = {"rule": __doc__.split("규칙(사람 채점 전에 고정):")[1].strip(), "judge_tag": TAG_JUDGE,
         "answers_sha256": hashlib.sha256(ANSWERS.read_bytes()).hexdigest(),
         "flagged": flagged, "ok": sorted(ok[:N_OK]), "pool": {"flagged": len(flagged), "ok": len(ok)}}
    SAMPLE.write_text(json.dumps(s, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(SAMPLE, s["pool"], len(s["flagged"]), len(s["ok"]))
    return s


def review() -> Path:
    s, it = json.loads(SAMPLE.read_text(encoding="utf-8")), items()
    if s["answers_sha256"] != hashlib.sha256(ANSWERS.read_bytes()).hexdigest():
        raise SystemExit("답변 파일이 표본을 고를 때와 다름")
    rows = {r["q_id"]: r for r in map(json.loads, ANSWERS.read_text(encoding="utf-8").splitlines())}
    qs = s["flagged"] + s["ok"]
    tag = hashlib.sha256((SEED + json.dumps(qs)).encode()).hexdigest()[:12]
    view = [{"q": q, "question": it[q]["question"], "ref": it[q]["answer"], "evidence": it[q]["evidence"],
             "answer": rows[q]["answer"], "context": rows[q]["context"]} for q in qs]   # 그룹·LLM 판정은 넣지 않음
    random.Random(tag + ":order").shuffle(view)
    html = (kj.TEMPLATE.replace(TIP_OLD, TIP_NEW).replace('KEY="kj-"+TAG', 'KEY="gc-"+TAG')
            .replace("kappa_judge_${TAG}", "gold_check_${TAG}")
            .replace("__ITEMS__", json.dumps(view, ensure_ascii=False).replace("</", "<\\/")).replace("__TAG__", tag))
    out = ROOT / "data" / "evalset" / "work" / "gold_check"
    out.mkdir(parents=True, exist_ok=True)
    (out / "review.html").write_text(html, encoding="utf-8")
    print(out / "review.html", len(view), "tag", tag)
    return out / "review.html"


def score(human: Path) -> dict:
    s, g = json.loads(SAMPLE.read_text(encoding="utf-8")), llm()
    h = json.loads(human.read_text(encoding="utf-8"))
    m3 = {"correct": "정확", "partial": "부분", "incorrect": "오답"}
    res: dict = {"judge_tag": TAG_JUDGE, "rubric_hash": J.rubric_hash(), "human_tag": h["tag"], "groups": {}}
    allpairs = []
    for grp in ("flagged", "ok"):
        pairs = [(q, m3[g[q]["correctness"]], h["results"][q]["v"]) for q in s[grp] if (h["results"].get(q) or {}).get("v")]
        allpairs += pairs
        res["groups"][grp] = {"n": len(pairs), "pool": s["pool"][grp],
                              "llm_strict": [q for q, x, y in pairs if x != "정확" and y == "정확"],
                              "llm_missed": [q for q, x, y in pairs if x == "정확" and y != "정확"],
                              "agree_3level": sum(x == y for _, x, y in pairs)}
    a = [int(x == "정확") for _, x, _ in allpairs]
    b = [int(y == "정확") for _, _, y in allpairs]
    res["n"] = len(allpairs)
    res["kappa_binary"] = round(kj.cohen_kappa(a, b), 4)
    res["table_llm_x_human"] = {f"{x}/{y}": n for (x, y), n in sorted(collections.Counter((x, y) for _, x, y in allpairs).items())}
    ok = res["groups"]["ok"]
    k, n = len(ok["llm_missed"]), ok["n"]
    if n:   # 놓침 비율의 Wilson 95% 구간 → 156개로 넓힌 추정 건수
        z = 1.96; p = k / n
        c = (p + z * z / (2 * n)) / (1 + z * z / n); w = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / (1 + z * z / n)
        res["missed_rate_ok_pool"] = [round(p, 3), round(max(0, c - w), 3), round(min(1, c + w), 3)]
        res["missed_est_in_pool"] = [round(p * ok["pool"], 1), round(max(0, c - w) * ok["pool"], 1), round(min(1, c + w) * ok["pool"], 1)]
    res["memos"] = {q: h["results"][q].get("memo", "") for q, _, _ in allpairs if h["results"][q].get("memo")}
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["pick", "review", "score"])
    ap.add_argument("args", nargs="*")
    a = ap.parse_args()
    if a.cmd == "pick":
        pick()
    elif a.cmd == "review":
        review()
    else:
        score(Path(a.args[0]))
