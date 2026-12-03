"""P3 실패 자동 분류(E4, dev 190) + 사람 확인 30건(R-090).

    .venv/bin/python scripts/failures.py classify   # → plan/evidence/P3_failures.json (자동 분류, 커밋)
    .venv/bin/python scripts/failures.py review     # 사람 확인 화면(30건)
    .venv/bin/python scripts/failures.py score <내려받은 failure_check_<TAG>.json>

규칙(사람 확인 전에 고정):
- 입력: E4 검색 run a4cbf0f4fa88(results/a4cbf0f4fa88_dev/retrieval.jsonl, 답 있는 174문항), E4 생성 답(results/gen/e4),
  E4 채점(results/gen/judge/047813af4b45).
- 실패 = 채점이 correct가 아니거나 grounded false인 답.
- 자동 분류(앞에서부터 첫 해당):
  U1 무답 문항에 구체적 답을 냄 / R1 검색 실패: 정답 청크가 생성 문맥(상위 5)에 없음 /
  G1 잘못된 거절: 정답 청크가 문맥에 있는데 '문서에 없음' / G2 생성 오답·부분: 정답 청크가 문맥에 있는데 correct 아님 /
  G3 근거 이탈: correct지만 grounded false.
  R1은 상위 1위 청크가 정답 문서인지(같은 문서의 다른 부분) 다른 문서인지 함께 적는다.
- 사람 확인: 실패 전부 + 성공(OK) 무작위로 30건을 채움(SEED). 사람은 자동 분류를 보고 '맞음/다른 분류/실패 아님'을 고르고,
  다른 분류면 고른다. 보고: 자동 분류 일치율, 사람 기준 분류 분포, 'LLM이 엄격해서 실패로 잡힌 건'(사람: 실패 아님) 수.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragkit import indexer  # noqa: E402
EVALSET = ROOT / "data" / "evalset" / "evalset_v1.jsonl"
RETRIEVAL = ROOT / "results" / "a4cbf0f4fa88_dev" / "retrieval.jsonl"
ANSWERS = ROOT / "results" / "gen" / "e4" / "answers.jsonl"
JUDGED = ROOT / "results" / "gen" / "judge" / "047813af4b45" / "judgments.jsonl"
OUT = ROOT / "plan" / "evidence" / "P3_failures.json"
SEED = "failure-check-v1"
N_CHECK = 30
NOT_IN_DOCS = "문서에 없음"
CATS = {"U1": "무답 문항에 구체적 답", "R1": "검색 실패(정답 청크가 문맥에 없음)", "G1": "잘못된 거절",
        "G2": "생성 오답·부분(정답 청크는 문맥에 있음)", "G3": "근거 이탈(정답이지만 발췌에 없는 단정)"}


def load(p: Path) -> dict:
    return {r["q_id"]: r for r in map(json.loads, p.read_text(encoding="utf-8").splitlines()) if r.get("q_id")}


def classify() -> dict:
    it, R, A, G = load(EVALSET), load(RETRIEVAL), load(ANSWERS), {q: r["grade"] for q, r in load(JUDGED).items()}
    rows = []
    for q in sorted(A):
        g, ans = G[q], A[q]["answer"].strip()
        ok = g["correctness"] == "correct" and g["grounded"]
        row = {"q_id": q, "qtype": it[q]["qtype"], "source": it[q]["source"], "correctness": g["correctness"],
               "grounded": g["grounded"], "judge_reason": g["reason"], "cat": "OK"}
        if it[q]["qtype"] == "unanswerable":
            row["cat"] = "OK" if g["correctness"] == "correct" else "U1"
        elif not ok:
            rank = R[q]["rank"]
            ctx_ids = A[q]["context_chunk_ids"]
            in_ctx = rank is not None and rank <= len(ctx_ids)
            if not in_ctx:
                row["cat"] = "R1"
                row["rank"] = rank
            elif ans.startswith(NOT_IN_DOCS):
                row["cat"] = "G1"
            elif g["correctness"] != "correct":
                row["cat"] = "G2"
            else:
                row["cat"] = "G3"
        rows.append(row)
    # R1: 문맥 블록 제목('[n] 기관 문서명')으로 정답 문서가 문맥에 들어왔는지(같은 문서의 다른 부분) 본다
    titles = {r["doc_id"]: f"{r['org']} {r['title']}" for r in indexer.manifest_rows()}
    for r in rows:
        if r["cat"] == "R1":
            heads = [ln.split("] ", 1)[1] for ln in A[r["q_id"]]["context"].split("\n") if ln.startswith("[") and "] " in ln and ln[1:ln.index("]")].isdigit()]
            r["gold_doc_in_context"] = titles[it[r["q_id"]]["doc_id"]] in heads
            r["top1_title"] = heads[0] if heads else ""
    res = {"rule": __doc__.split("규칙(사람 확인 전에 고정):")[1].strip(), "n": len(rows),
           "counts": dict(collections.Counter(r["cat"] for r in rows)), "rows": rows}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(OUT, res["counts"])
    return res


TEMPLATE = r"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>실패 분류 확인</title><style>
body{margin:0;font-family:-apple-system,"Apple SD Gothic Neo",sans-serif;background:#f6f7f9;color:#1d1d1f}.wrap{max-width:1000px;margin:0 auto;padding:16px}
.card{background:#fff;border:1px solid #dde1e6;border-radius:10px;padding:14px 16px}.k{font-size:12px;color:#666;margin:8px 0 3px}.q{font-size:16px;font-weight:600}
.a{background:#e8f5e9;padding:6px 8px;border-radius:6px}.ev{background:#fff8e1;padding:6px 8px;border-radius:6px;white-space:pre-wrap;font-size:14px}
.sys{background:#e3f2fd;padding:8px 10px;border-radius:6px;white-space:pre-wrap}.cat{background:#fce4ec;padding:6px 8px;border-radius:6px;font-weight:600}
pre{white-space:pre-wrap;font-family:inherit;font-size:13px;line-height:1.6;background:#fafafa;padding:8px;border-radius:6px;margin:0;max-height:360px;overflow:auto}
button{font-size:14px;padding:7px 12px;border-radius:8px;border:1px solid #aaa;background:#fff;cursor:pointer;margin:3px}button.on{background:#1565c0;color:#fff;border-color:#1565c0}
.tip{font-size:13px;background:#fff8e1;border:1px solid #ffe082;border-radius:8px;padding:9px 11px;line-height:1.6;margin-bottom:10px}.bar{display:flex;gap:8px;align-items:center;margin-bottom:10px}
textarea{width:100%;box-sizing:border-box;font-size:13px;margin-top:8px}</style></head><body><div class="wrap">
<div class="tip">자동 분류(분홍 칸)가 맞는지 봐 주세요. <b>맞음</b> / <b>다른 분류</b>(아래에서 고름) / <b>실패 아님</b>(시스템 답이 사실상 정답) 중 하나.
분류: U1 무답 문항에 구체적 답 · R1 검색 실패(정답 청크가 문맥에 없음) · G1 잘못된 거절 · G2 생성 오답·부분(정답 청크는 문맥에 있음) · G3 근거 이탈(정답이지만 발췌에 없는 단정) · OK 성공.
'채점 이유'는 LLM 채점자의 설명입니다. 참고용이며 그대로 믿지 않아도 됩니다.</div>
<div class="bar"><button onclick="go(-1)">← 이전</button><b id="pos"></b><button onclick="go(1)">다음 →</button><span id="prog"></span><span style="flex:1"></span><button onclick="download()">결과 내려받기</button></div>
<div id="main"></div></div><script>
const S=__ITEMS__,TAG="__TAG__",KEY="fc-"+TAG,C=__CATS__;let R={},i=0;try{R=JSON.parse(localStorage.getItem(KEY)||"{}")}catch(e){}
const esc=s=>(s||"").replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));const save=()=>{try{localStorage.setItem(KEY,JSON.stringify(R))}catch(e){}};
function put(k,v){R[S[i].q]={...(R[S[i].q]||{}),[k]:v};save();render()}
function go(d){i=Math.max(0,Math.min(S.length-1,i+d));render()}
function render(){const s=S[i],r=R[s.q]||{};document.getElementById('pos').textContent=`${i+1} / ${S.length}`;
 document.getElementById('prog').textContent=`확인 ${S.filter(x=>R[x.q]&&R[x.q].v&&(R[x.q].v!=='다른 분류'||R[x.q].cat)).length}건`;
 const vs=["맞음","다른 분류","실패 아님"];
 document.getElementById('main').innerHTML=`<div class="card"><div class="k">자동 분류</div><div class="cat">${s.cat} ${esc(C[s.cat]||'성공')}</div>
 <div class="k">질문</div><div class="q">${esc(s.question)}</div><div class="k">참고 답</div><div class="a">${esc(s.ref)}</div>
 <div class="k">근거 문장</div><div class="ev">${esc(s.evidence||'(무답 문항)')}</div><div class="k">시스템 답</div><div class="sys">${esc(s.answer)}</div>
 <div class="k">채점 이유(LLM)</div><div>${esc(s.reason)}</div>
 <details><summary>시스템이 받은 문서 발췌 보기</summary><pre>${esc(s.context)}</pre></details>
 <div style="margin-top:10px">${vs.map(v=>`<button class="${r.v===v?'on':''}" onclick="put('v','${v}')">${v}</button>`).join('')}</div>
 ${r.v==='다른 분류'?`<div>${Object.keys(C).concat(['OK']).filter(c=>c!==s.cat).map(c=>`<button class="${r.cat===c?'on':''}" onclick="put('cat','${c}')">${c}</button>`).join('')}</div>`:''}
 <textarea rows="2" placeholder="메모" oninput="R[S[i].q]={...(R[S[i].q]||{}),memo:this.value};save()">${esc(r.memo||'')}</textarea></div>`}
document.addEventListener('keydown',e=>{if(e.target.tagName==="TEXTAREA")return;if(e.key==="ArrowRight")go(1);else if(e.key==="ArrowLeft")go(-1)});
function download(){const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([JSON.stringify({tag:TAG,results:R},null,1)],{type:"application/json"}));a.download=`failure_check_${TAG}.json`;a.click()}
render();</script></body></html>"""


def sample(res: dict) -> list[str]:
    fails = sorted(r["q_id"] for r in res["rows"] if r["cat"] != "OK")
    oks = sorted(r["q_id"] for r in res["rows"] if r["cat"] == "OK")
    random.Random(SEED).shuffle(oks)
    return fails + sorted(oks[:max(0, N_CHECK - len(fails))])


def review() -> Path:
    res = json.loads(OUT.read_text(encoding="utf-8"))
    it, A = load(EVALSET), load(ANSWERS)
    by = {r["q_id"]: r for r in res["rows"]}
    qs = sample(res)
    tag = hashlib.sha256((SEED + json.dumps(qs)).encode()).hexdigest()[:12]
    view = [{"q": q, "cat": by[q]["cat"], "question": it[q]["question"], "ref": it[q]["answer"], "evidence": it[q]["evidence"],
             "answer": A[q]["answer"], "context": A[q]["context"], "reason": by[q]["judge_reason"]} for q in qs]
    random.Random(tag + ":order").shuffle(view)
    out = ROOT / "data" / "evalset" / "work" / "failure_check"
    out.mkdir(parents=True, exist_ok=True)
    (out / "review.html").write_text(TEMPLATE.replace("__ITEMS__", json.dumps(view, ensure_ascii=False).replace("</", "<\\/"))
                                     .replace("__TAG__", tag).replace("__CATS__", json.dumps(CATS, ensure_ascii=False)), encoding="utf-8")
    print(out / "review.html", len(view), "tag", tag, "| 실패", sum(v["cat"] != "OK" for v in view), "성공", sum(v["cat"] == "OK" for v in view))
    return out / "review.html"


def score(human: Path) -> dict:
    res = json.loads(OUT.read_text(encoding="utf-8"))
    by = {r["q_id"]: r for r in res["rows"]}
    h = json.loads(human.read_text(encoding="utf-8"))["results"]
    final = {}
    for q, x in h.items():
        if not x.get("v"):
            continue
        final[q] = by[q]["cat"] if x["v"] == "맞음" else ("OK" if x["v"] == "실패 아님" else x.get("cat"))
    auto = collections.Counter(by[q]["cat"] for q in final)
    human_c = collections.Counter(final.values())
    out = {"n": len(final), "agree": sum(final[q] == by[q]["cat"] for q in final),
           "auto_counts": dict(auto), "human_counts": dict(human_c),
           "changed": [{"q_id": q, "auto": by[q]["cat"], "human": final[q], "memo": h[q].get("memo", "")} for q in final if final[q] != by[q]["cat"]],
           "not_failure_by_human": [q for q in final if by[q]["cat"] != "OK" and final[q] == "OK"],
           "memos": {q: h[q]["memo"] for q in final if h[q].get("memo")}}
    out["confusion"] = dict(collections.Counter(f"{by[q]['cat']}→{final[q]}" for q in final))
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["classify", "review", "score"])
    ap.add_argument("args", nargs="*")
    a = ap.parse_args()
    {"classify": lambda: classify(), "review": lambda: review(), "score": lambda: score(Path(a.args[0]))}[a.cmd]()
