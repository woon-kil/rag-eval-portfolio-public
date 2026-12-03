"""채점 LLM과 사람 판정의 일치도 κ (P2 성공 기준: 50건, 오답 의심 절반, 이진화 기준 사전 고정, κ >= 0.6).

    .venv/bin/python scripts/kappa_judge.py pick                     # 표본 50 고르기 → data/evalset/kappa_judge_sample.json (커밋)
    .venv/bin/python scripts/kappa_judge.py gen                      # P620: qwen 답 생성 → results/kj/<run_hash>/answers.jsonl
    .venv/bin/python scripts/kappa_judge.py prepare <answers_dir>    # 맥북: 채점 배치 입력 + 최악 비용(호출 없음)
    .venv/bin/python scripts/kappa_judge.py smoke|submit <TAG> --cap N --approval R-0xx
    .venv/bin/python scripts/kappa_judge.py fetch <TAG>
    .venv/bin/python scripts/kappa_judge.py review <answers_dir>     # 사람 채점 화면(채점 LLM 결과 안 보임)
    .venv/bin/python scripts/kappa_judge.py score <TAG> <내려받은 kappa_judge_<TAG>.json>

규칙(채점 전에 고정):
- 표본: evalset-v1 dev의 답 있는 문항(test 제외)에서 E0 기준선(run 626355a955a0, 판정 v4) 결과로
  '오답 의심' 25 = 상위 10 안에 정답 청크가 없음, '정상' 25 = 정답 청크가 3위 안. 각각 SEED로 섞어 앞에서부터.
- 생성: base 설정 그대로(qwen3.6:27b 고정 digest, think false, temperature 0, seed 42, 문맥 3,000토큰), E0 검색 상위 10에서 문맥 구성.
- 채점 LLM: src/ragkit/judge.py(RUBRIC·SCHEMA, rubric_hash 고정) 그대로, gpt-6.1-sol Batch.
- 사람: 같은 채점표(정확·부분·오답)를 같은 정보(질문·참고 답·근거·시스템이 받은 발췌·시스템 답)로 판정. 채점 LLM 결과는 보지 않음.
- 이진화(사전 고정): correct = 1, partial·incorrect = 0. κ는 이 이진값으로. 3단계 일치율도 함께 보고.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import importlib.util
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragkit import api_cost, indexer  # noqa: E402
from ragkit import judge as J  # noqa: E402
from ragkit.config import check_pinned_models, index_hash, load_config, run_hash  # noqa: E402
from ragkit.metrics import RetrievedChunk  # noqa: E402

BASE_RUN = ROOT / "results" / "626355a955a0_dev"
SAMPLE = ROOT / "data" / "evalset" / "kappa_judge_sample.json"
EVALSET = ROOT / "data" / "evalset" / "evalset_v1.jsonl"
CONFIG = ROOT / "configs" / "exp_e0_v1.yaml"
OUT = ROOT / "results" / "kj"
LEDGER = ROOT / "plan" / "evidence" / "api_spend.jsonl"
SEED = "kappa-judge-v1"
N_EACH = 25
_spec = importlib.util.spec_from_file_location("ja", ROOT / "scripts" / "judge_answers.py")
ja = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(ja)


def items() -> dict:
    return {json.loads(l)["q_id"]: json.loads(l) for l in EVALSET.read_text(encoding="utf-8").splitlines()}


def pick() -> dict:
    it = items()
    recs = [json.loads(l) for l in (BASE_RUN / "retrieval.jsonl").read_text(encoding="utf-8").splitlines()]
    sus = sorted(r["q_id"] for r in recs if r["rank"] is None and it[r["q_id"]]["split"] == "dev")
    ok = sorted(r["q_id"] for r in recs if r["rank"] is not None and r["rank"] <= 3 and it[r["q_id"]]["split"] == "dev")
    rng = random.Random(SEED)
    rng.shuffle(sus); rng.shuffle(ok)
    s = {"rule": __doc__.split("규칙(채점 전에 고정):")[1].strip(), "base_run": BASE_RUN.name,
         "evalset_sha256": hashlib.sha256(EVALSET.read_bytes()).hexdigest(),
         "suspect": sorted(sus[:N_EACH]), "normal": sorted(ok[:N_EACH]), "pool": {"suspect": len(sus), "normal": len(ok)}}
    SAMPLE.write_text(json.dumps(s, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(SAMPLE, s["pool"], len(s["suspect"]), len(s["normal"]))
    return s


def chunks() -> dict:
    h = index_hash(load_config(CONFIG))
    return {c["chunk_id"]: c for c in map(json.loads, (ROOT / "data/index" / h / "chunks.jsonl").read_text(encoding="utf-8").splitlines())}


def gen() -> Path:
    """P620: 기준선 실행의 상위 10 청크로 문맥을 만들고 qwen으로 답을 생성(검색을 다시 하지 않아 기준선과 같은 문맥)."""
    from ragkit.generation import OllamaGenerator, build_context, prompt_hash
    cfg = load_config(CONFIG)
    if w := check_pinned_models(cfg):
        raise SystemExit("재현성 경고: " + "; ".join(w))
    s = json.loads(SAMPLE.read_text(encoding="utf-8"))
    if s["evalset_sha256"] != hashlib.sha256(EVALSET.read_bytes()).hexdigest():
        raise SystemExit("평가셋이 표본을 고를 때와 다름")
    it, ch = items(), chunks()
    top = {r["q_id"]: r["top_chunk_ids"] for r in map(json.loads, (BASE_RUN / "retrieval.jsonl").read_text(encoding="utf-8").splitlines())}
    titles = {r["doc_id"]: f"{r['org']} {r['title']}" for r in indexer.manifest_rows()}
    budget = int(cfg["generation"]["context_token_budget"])
    gen_ = OllamaGenerator(cfg["generation"])
    gen_.check_digest(); gen_.unload()
    rows = []
    try:
        for q in s["suspect"] + s["normal"]:
            context, used = build_context([RetrievedChunk(c, ch[c]["doc_id"], ch[c]["text"]) for c in top[q]], titles, budget)
            g = gen_.generate(it[q]["question"], context)
            rows.append({"q_id": q, "group": "suspect" if q in s["suspect"] else "normal", "answer": g.answer,
                         "context_chunk_ids": used, "total_ms": round(g.total_ms, 1)})
            print(q, f"{g.total_ms/1000:.1f}s", file=sys.stderr)
    finally:
        gen_.unload()
    out = OUT / run_hash(cfg)
    out.mkdir(parents=True, exist_ok=True)
    (out / "answers.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    (out / "meta.json").write_text(json.dumps({"run_hash": run_hash(cfg), "model": cfg["generation"]["model"], "digest": cfg["generation"]["digest"],
                                               "prompt_hash": prompt_hash(), "sample_sha256": hashlib.sha256(SAMPLE.read_bytes()).hexdigest(),
                                               "base_run": BASE_RUN.name, "n": len(rows)}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(out)
    return out


def contexts(rows: list[dict]) -> dict[str, str]:
    from ragkit.generation import build_context
    ch = chunks()
    titles = {r["doc_id"]: f"{r['org']} {r['title']}" for r in indexer.manifest_rows()}
    return {r["q_id"]: build_context([RetrievedChunk(c, ch[c]["doc_id"], ch[c]["text"]) for c in r["context_chunk_ids"]], titles, 10**9)[0]
            for r in rows}


def load_answers(d: Path) -> list[dict]:
    return [json.loads(l) for l in (d / "answers.jsonl").read_text(encoding="utf-8").splitlines()]


def prepare(d: Path) -> str:
    rows, it = load_answers(d), items()
    ctx = contexts(rows)
    lines = [{"custom_id": r["q_id"], "method": "POST", "url": "/v1/responses",
              "body": J.request_body(J.user_text(it[r["q_id"]]["question"], it[r["q_id"]]["answer"], it[r["q_id"]]["evidence"], ctx[r["q_id"]], r["answer"]))}
             for r in rows]
    tag = hashlib.sha256((J.rubric_hash() + (d / "answers.jsonl").read_text(encoding="utf-8")).encode()).hexdigest()[:12]
    random.Random(tag).shuffle(lines)
    out = OUT / "judge" / tag
    out.mkdir(parents=True, exist_ok=True)
    (out / "batch_input.jsonl").write_text("\n".join(json.dumps(l, ensure_ascii=False) for l in lines) + "\n", encoding="utf-8")
    texts = [json.dumps(l["body"], ensure_ascii=False) for l in lines]
    worst = {m: api_cost.worst_case_usd(J.JUDGE_MODEL, m, texts, J.MAX_OUTPUT_TOKENS) for m in ("batch", "standard")}
    plan = {"tag": tag, "rubric_hash": J.rubric_hash(), "judge_model": J.JUDGE_MODEL, "answers_dir": str(d.relative_to(ROOT)),
            "answers_sha256": hashlib.sha256((d / "answers.jsonl").read_bytes()).hexdigest(), "worst_case": worst,
            "price_source": api_cost.PRICES[J.JUDGE_MODEL]["source"]}
    (out / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(plan, ensure_ascii=False, indent=1))
    return tag


def smoke(tag: str, cap: float, approval: str) -> None:
    out = OUT / "judge" / tag
    line = json.loads((out / "batch_input.jsonl").read_text(encoding="utf-8").splitlines()[0])
    worst = api_cost.worst_case_usd(J.JUDGE_MODEL, "standard", [json.dumps(line["body"], ensure_ascii=False)], J.MAX_OUTPUT_TOKENS)
    api_cost.check_budget(worst["usd_upper"], cap, LEDGER, approval)
    resp = ja.client().responses.create(**line["body"]).model_dump()
    g, u = J.parse_output(resp)
    cost = api_cost.usd(J.JUDGE_MODEL, "standard", u.get("input_tokens", 0), u.get("output_tokens", 0))
    api_cost.record(LEDGER, {"date": time.strftime("%Y-%m-%d %H:%M"), "approval": approval, "purpose": f"채점 κ 형식 확인 1건({tag})",
                             "mode": "standard", "requests": 1, "usd_upper": worst["usd_upper"], "input_tokens": u.get("input_tokens", 0),
                             "output_tokens": u.get("output_tokens", 0), "usd_actual": round(cost, 6)})
    print("형식", "정상" if g else "실패", "| 토큰", u.get("input_tokens"), u.get("output_tokens"), "| 비용 $", round(cost, 5))


def submit(tag: str, cap: float, approval: str) -> None:
    out = OUT / "judge" / tag
    if (out / "batch.json").exists():
        raise SystemExit("이미 제출함")
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    left = api_cost.check_budget(plan["worst_case"]["batch"]["usd_upper"], cap, LEDGER, approval)
    c = ja.client()
    f = c.files.create(file=(out / "batch_input.jsonl").open("rb"), purpose="batch")
    b = c.batches.create(input_file_id=f.id, endpoint="/v1/responses", completion_window="24h", metadata={"tag": tag, "approval": approval})
    (out / "batch.json").write_text(json.dumps({"batch_id": b.id, "approval": approval, "cap": cap, "left_before": left,
                                                "submitted": time.strftime("%Y-%m-%d %H:%M")}, indent=1), encoding="utf-8")
    print("제출", b.id, "| 최악 $", plan["worst_case"]["batch"]["usd_upper"], "| 남은 예산 $", left)


def fetch(tag: str) -> None:
    out = OUT / "judge" / tag
    info = json.loads((out / "batch.json").read_text(encoding="utf-8"))
    c = ja.client()
    b = c.batches.retrieve(info["batch_id"])
    print("상태", b.status, "| 요청", b.request_counts)
    if b.status != "completed" or (out / "judgments.jsonl").exists():
        return
    raw = c.files.content(b.output_file_id).text
    (out / "batch_output.jsonl").write_text(raw, encoding="utf-8")
    rows, tin, tout, bad = [], 0, 0, 0
    for line in raw.splitlines():
        r = json.loads(line)
        g, u = J.parse_output((r.get("response") or {}).get("body") or {})
        tin += u.get("input_tokens", 0); tout += u.get("output_tokens", 0); bad += g is None
        rows.append({"q_id": r["custom_id"], "grade": g, "usage": u})
    (out / "judgments.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    cost = api_cost.usd(J.JUDGE_MODEL, "batch", tin, tout)
    api_cost.record(LEDGER, {"date": time.strftime("%Y-%m-%d %H:%M"), "approval": info["approval"], "purpose": f"채점 κ 50건({tag})",
                             "mode": "batch", "requests": len(rows), "usd_upper": plan["worst_case"]["batch"]["usd_upper"],
                             "input_tokens": tin, "output_tokens": tout, "usd_actual": round(cost, 6), "batch_id": info["batch_id"], "unparsed": bad})
    print("결과", len(rows), "| 파싱 실패", bad, "| 토큰", tin, tout, "| 실제 비용 $", round(cost, 4))   # 판정 내용은 출력하지 않음


TEMPLATE = r"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>답변 채점</title><style>
body{margin:0;font-family:-apple-system,"Apple SD Gothic Neo",sans-serif;background:#f6f7f9;color:#1d1d1f}
.wrap{max-width:1000px;margin:0 auto;padding:16px}.card{background:#fff;border:1px solid #dde1e6;border-radius:10px;padding:14px 16px;margin-bottom:10px}
.k{font-size:12px;color:#666;margin:8px 0 3px}.q{font-size:16px;font-weight:600}.a{background:#e8f5e9;padding:6px 8px;border-radius:6px}.ev{background:#fff8e1;padding:6px 8px;border-radius:6px;white-space:pre-wrap;font-size:14px}
.sys{background:#e3f2fd;padding:8px 10px;border-radius:6px;white-space:pre-wrap;font-size:15px}
pre{white-space:pre-wrap;font-family:inherit;font-size:13px;line-height:1.6;background:#fafafa;padding:8px;border-radius:6px;margin:0;max-height:360px;overflow:auto}
button{font-size:15px;padding:8px 14px;border-radius:8px;border:1px solid #aaa;background:#fff;cursor:pointer}button.on{background:#1565c0;color:#fff;border-color:#1565c0}
.tip{font-size:13px;background:#fff8e1;border:1px solid #ffe082;border-radius:8px;padding:9px 11px;line-height:1.6;margin-bottom:10px}.bar{display:flex;gap:8px;align-items:center;margin-bottom:10px}
textarea{width:100%;box-sizing:border-box;font-size:13px;margin-top:8px}details{margin-top:8px}</style></head><body><div class="wrap">
<div class="tip"><b>시스템 답</b>(파란 칸)을 참고 답·근거와 비교해 채점합니다. <b>정확</b>: 핵심(금액·기간·비율·대상·조건)이 맞고 빠진 게 없음(표현이 달라도 뜻이 같으면 정확).
<b>부분</b>: 핵심 일부만 맞거나 질문이 요구한 조건이 빠짐, 또는 맞는 답과 틀린 내용이 섞임. <b>오답</b>: 핵심이 틀림(다른 숫자·다른 기관 내용), 또는 답이 있는데 '문서에 없음'처럼 거절.
시스템이 받은 발췌는 접혀 있습니다(필요하면 펼쳐 보기). 단축키 1 정확 · 2 부분 · 3 오답 · ←/→.<br><b>주의(I-049)</b>: 일부 문항은 검색이 정답 문서를 못 찾아, 시스템이 받은 발췌가 <b>다른 기관 문서</b>이거나 같은 문서의 다른 부분입니다. 이 채점은 <b>사용자가 맞는 답을 받았는지(최종 답의 정확성)</b>를 봅니다. 발췌에 답이 없어 '문서에 없음'이라고 정직하게 거절했더라도, 참고 답이 있으면 <b>오답</b>입니다(정직한 거절은 별도의 근거 충실성 점수에서 따로 인정).</div>
<div class="bar"><button onclick="go(-1)">← 이전</button><b id="pos"></b><button onclick="go(1)">다음 →</button><span id="prog"></span><span style="flex:1"></span><button onclick="download()">결과 내려받기</button></div>
<div id="main"></div></div><script>
const S=__ITEMS__,TAG="__TAG__",KEY="kj-"+TAG;let R={},i=0;try{R=JSON.parse(localStorage.getItem(KEY)||"{}")}catch(e){}
const esc=s=>(s||"").replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));const save=()=>{try{localStorage.setItem(KEY,JSON.stringify(R))}catch(e){}};
const V=["정확","부분","오답"];
function setv(v){R[S[i].q]={...(R[S[i].q]||{}),v};save();render();setTimeout(()=>go(1),120)}
function memo(el){R[S[i].q]={...(R[S[i].q]||{}),memo:el.value};save()}
function go(d){i=Math.max(0,Math.min(S.length-1,i+d));render()}
function render(){const s=S[i],r=R[s.q]||{};document.getElementById('pos').textContent=`${i+1} / ${S.length}`;
 document.getElementById('prog').textContent=`채점 ${S.filter(x=>R[x.q]&&R[x.q].v).length}건`;
 document.getElementById('main').innerHTML=`<div class="card"><div class="k">질문</div><div class="q">${esc(s.question)}</div>
 <div class="k">참고 답</div><div class="a">${esc(s.ref)}</div><div class="k">근거 문장</div><div class="ev">${esc(s.evidence)}</div>
 <div class="k">시스템 답</div><div class="sys">${esc(s.answer)}</div>
 <details><summary>시스템이 받은 문서 발췌 보기</summary><pre>${esc(s.context)}</pre></details>
 <div style="display:flex;gap:8px;margin-top:12px">${V.map((v,k)=>`<button class="${r.v===v?'on':''}" onclick="setv('${v}')">${k+1} ${v}</button>`).join('')}</div>
 <textarea rows="1" placeholder="메모" oninput="memo(this)">${esc(r.memo||'')}</textarea></div>`}
document.addEventListener('keydown',e=>{if(e.target.tagName==="TEXTAREA")return;if("123".includes(e.key)&&e.key)setv(V[+e.key-1]);else if(e.key==="ArrowRight")go(1);else if(e.key==="ArrowLeft")go(-1)});
function download(){const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([JSON.stringify({tag:TAG,results:R},null,1)],{type:"application/json"}));a.download=`kappa_judge_${TAG}.json`;a.click()}
render();</script></body></html>"""


def review(d: Path) -> Path:
    rows, it = load_answers(d), items()
    ctx = contexts(rows)
    tag = hashlib.sha256((J.rubric_hash() + (d / "answers.jsonl").read_text(encoding="utf-8")).encode()).hexdigest()[:12]
    view = [{"q": r["q_id"], "question": it[r["q_id"]]["question"], "ref": it[r["q_id"]]["answer"], "evidence": it[r["q_id"]]["evidence"],
             "answer": r["answer"], "context": ctx[r["q_id"]]} for r in rows]       # group(의심 여부)·채점 LLM 결과는 넣지 않음
    random.Random(tag + ":order").shuffle(view)
    out = ROOT / "data" / "evalset" / "work" / "kappa_judge"
    out.mkdir(parents=True, exist_ok=True)
    (out / "review.html").write_text(TEMPLATE.replace("__ITEMS__", json.dumps(view, ensure_ascii=False).replace("</", "<\\/")).replace("__TAG__", tag),
                                     encoding="utf-8")
    print(out / "review.html", len(view), "tag", tag)
    return out / "review.html"


def cohen_kappa(a: list[int], b: list[int]) -> float:
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return 1.0 if pe == 1 else (po - pe) / (1 - pe)


def score(tag: str, human: Path) -> dict:
    out = OUT / "judge" / tag
    llm = {r["q_id"]: r["grade"] for r in map(json.loads, (out / "judgments.jsonl").read_text(encoding="utf-8").splitlines())}
    h = json.loads(human.read_text(encoding="utf-8"))
    if h["tag"] != tag:
        raise SystemExit("태그 불일치")
    s = json.loads(SAMPLE.read_text(encoding="utf-8"))
    m3 = {"correct": "정확", "partial": "부분", "incorrect": "오답"}
    pairs = [(q, m3[llm[q]["correctness"]], h["results"][q]["v"]) for q in s["suspect"] + s["normal"]
             if llm.get(q) and (h["results"].get(q) or {}).get("v")]
    a, b = [int(x == "정확") for _, x, _ in pairs], [int(y == "정확") for _, _, y in pairs]
    res = {"tag": tag, "rubric_hash": J.rubric_hash(), "n": len(pairs), "kappa_binary": round(cohen_kappa(a, b), 4),
           "agree_binary": sum(x == y for x, y in zip(a, b)), "agree_3level": sum(x == y for _, x, y in pairs),
           "table_llm_x_human": {f"{x}/{y}": n for (x, y), n in sorted(collections.Counter((x, y) for _, x, y in pairs).items())},
           "by_group": {g: {"n": sum(q in s[g] for q, _, _ in pairs), "llm_correct": sum(q in s[g] and x == "정확" for q, x, _ in pairs),
                            "human_correct": sum(q in s[g] and y == "정확" for q, _, y in pairs)} for g in ("suspect", "normal")},
           "disagree_binary": [{"q_id": q, "llm": x, "human": y, "memo": h["results"][q].get("memo", "")} for q, x, y in pairs if (x == "정확") != (y == "정확")]}
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["pick", "gen", "prepare", "smoke", "submit", "fetch", "review", "score"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--cap", type=float)
    ap.add_argument("--approval")
    a = ap.parse_args()
    if a.cmd == "pick":
        pick()
    elif a.cmd == "gen":
        gen()
    elif a.cmd in ("prepare", "review"):
        (prepare if a.cmd == "prepare" else review)(ROOT / a.args[0])
    elif a.cmd in ("smoke", "submit"):
        if a.cap is None or not a.approval:
            raise SystemExit("--cap과 --approval이 필요함")
        (smoke if a.cmd == "smoke" else submit)(a.args[0], a.cap, a.approval)
    elif a.cmd == "fetch":
        fetch(a.args[0])
    else:
        score(a.args[0], Path(a.args[1]))
