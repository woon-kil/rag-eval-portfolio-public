"""정답 판정(is_hit)과 사람 판정의 일치도 κ (P2 성공 기준: 질문-청크 50쌍, κ >= 0.8).

    .venv/bin/python scripts/kappa_hit.py build                 # data/evalset/work/kappa_hit/review.html (원문 포함, 커밋 안 함)
    .venv/bin/python scripts/kappa_hit.py score <내려받은 kappa_hit_<TAG>.json>

표본 규칙(사람 판정을 받기 전에 고정):
- 출처: E0 재측정(run 3223a6fdf614, evalset-v1 dev)의 질문별 상위 10 청크. test 문항은 쓰지 않는다.
- 맞음 25쌍: 상위 10 안에서 is_hit가 처음 참인 청크가 있는 질문 중 시드 난수로 25개, 그 청크.
- 틀림 25쌍: 나머지 질문에서, 상위 10 중 정답 문서와 같은 문서의 is_hit 거짓 청크(가장 높은 순위)가 있는 질문을 먼저,
  모자라면 1위 청크(is_hit 거짓)로 채워 시드 난수로 25개. 같은 문서 청크는 내용이 비슷해 판정이 어려운 쌍이다.
- 한 질문에서 한 쌍만. 화면 순서는 시드로 섞고, is_hit 값과 근거 문장은 보여 주지 않는다(질문·참고 답·청크만).
- 사람 판정 이진화(미리 고정): 청크만 읽고 참고 답의 핵심(숫자·대상·조건)을 확인할 수 있으면 '답 있음', 아니면 '답 없음'.
  핵심 일부만 있거나 잘려 있으면 '답 없음'.
- κ < 0.8이면 판정 임계값을 이 50쌍으로 한 번만 조정한 뒤 동결(대체 기준, 사람이 결정).
"""
from __future__ import annotations

import collections
import hashlib
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragkit import indexer  # noqa: E402
from ragkit.metrics import JUDGE_VERSION, RetrievedChunk, is_hit  # noqa: E402

RUN = ROOT / "results" / "3223a6fdf614_dev"
INDEX = "15fc7b013429"
OUT = ROOT / "data" / "evalset" / "work" / "kappa_hit"
N_POS = N_NEG = 25
SEED = "kappa-hit-v1"


def sample() -> list[dict]:
    items = {json.loads(l)["q_id"]: json.loads(l) for l in (ROOT / "data/evalset/evalset_v1.jsonl").read_text(encoding="utf-8").splitlines()}
    chunks = {c["chunk_id"]: c for c in map(json.loads, (ROOT / "data/index" / INDEX / "chunks.jsonl").read_text(encoding="utf-8").splitlines())}
    recs = [json.loads(l) for l in (RUN / "retrieval.jsonl").read_text(encoding="utf-8").splitlines()]
    pos, neg_same, neg_top = [], [], []
    for r in recs:
        it = items[r["q_id"]]
        assert it["split"] == "dev"
        top = [chunks[c] for c in r["top_chunk_ids"]]
        hits = [is_hit(RetrievedChunk(c["chunk_id"], c["doc_id"], c["text"]), it["doc_id"], it["evidence"]) for c in top]
        if any(hits):
            k = hits.index(True)
            pos.append({"q_id": r["q_id"], "chunk_id": top[k]["chunk_id"], "rank": k + 1, "is_hit": True, "kind": "맞음"})
        else:
            same = [k for k, c in enumerate(top) if c["doc_id"] == it["doc_id"]]
            k = same[0] if same else 0
            (neg_same if same else neg_top).append({"q_id": r["q_id"], "chunk_id": top[k]["chunk_id"], "rank": k + 1, "is_hit": False,
                                                    "kind": "틀림-같은문서" if same else "틀림-1위"})
    rng = random.Random(SEED)
    for x in (pos, neg_same, neg_top):
        rng.shuffle(x)
    picked = pos[:N_POS] + (neg_same + neg_top)[:N_NEG]
    random.Random(SEED + ":order").shuffle(picked)
    titles = {r["doc_id"]: f"{r['org']} · {r['title']}" for r in indexer.manifest_rows()}
    for n, p in enumerate(picked, 1):
        it, c = items[p["q_id"]], chunks[p["chunk_id"]]
        p.update(pid=f"p{n:02d}", question=it["question"], answer=it["answer"], chunk=c["text"], chunk_doc=titles.get(c["doc_id"], c["doc_id"]))
    return picked


TEMPLATE = r"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>정답 판정 검수</title><style>
body{margin:0;font-family:-apple-system,"Apple SD Gothic Neo",sans-serif;background:#f6f7f9;color:#1d1d1f}
.wrap{max-width:960px;margin:0 auto;padding:16px}.card{background:#fff;border:1px solid #dde1e6;border-radius:10px;padding:14px 16px;margin-bottom:10px}
.k{font-size:12px;color:#666;margin:6px 0 3px}.q{font-size:16px;font-weight:600}.a{font-size:15px;background:#e8f5e9;padding:6px 8px;border-radius:6px}
pre{white-space:pre-wrap;font-family:inherit;font-size:14px;line-height:1.65;background:#fafafa;padding:10px;border-radius:6px;margin:0}
button{font-size:15px;padding:8px 14px;border-radius:8px;border:1px solid #aaa;background:#fff;cursor:pointer}button.on{background:#1565c0;color:#fff;border-color:#1565c0}
.tip{font-size:13px;background:#fff8e1;border:1px solid #ffe082;border-radius:8px;padding:9px 11px;line-height:1.6;margin-bottom:10px}.bar{display:flex;gap:8px;align-items:center;margin-bottom:10px}
textarea{width:100%;box-sizing:border-box;font-size:13px;margin-top:8px}</style></head><body><div class="wrap">
<div class="tip">질문 하나와 검색된 청크 하나를 보여 드립니다. <b>이 청크만 읽고 참고 답의 핵심(숫자·대상·조건)을 확인할 수 있으면 '답 있음'</b>, 아니면 '답 없음'.
핵심 일부만 있거나 중간에 잘려 확인이 안 되면 '답 없음'입니다. 다른 기관 문서의 청크면 내용이 비슷해도 '답 없음'. 단축키 1 답 있음 · 2 답 없음 · ←/→.</div>
<div class="bar"><button onclick="go(-1)">← 이전</button><b id="pos"></b><button onclick="go(1)">다음 →</button><span id="prog"></span><span style="flex:1"></span><button onclick="download()">결과 내려받기</button></div>
<div id="main"></div></div><script>
const S=__ITEMS__,TAG="__TAG__",KEY="khit-"+TAG;let R={},i=0;try{R=JSON.parse(localStorage.getItem(KEY)||"{}")}catch(e){}
const esc=s=>(s||"").replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));const save=()=>{try{localStorage.setItem(KEY,JSON.stringify(R))}catch(e){}};
function setv(v){R[S[i].pid]={...(R[S[i].pid]||{}),v};save();render();setTimeout(()=>go(1),120)}
function memo(el){R[S[i].pid]={...(R[S[i].pid]||{}),memo:el.value};save()}
function go(d){i=Math.max(0,Math.min(S.length-1,i+d));render()}
function render(){const s=S[i],r=R[s.pid]||{};document.getElementById('pos').textContent=`${i+1} / ${S.length}`;
 document.getElementById('prog').textContent=`검수 ${S.filter(x=>R[x.pid]&&R[x.pid].v).length}건`;
 document.getElementById('main').innerHTML=`<div class="card"><div class="k">질문</div><div class="q">${esc(s.question)}</div><div class="k">참고 답</div><div class="a">${esc(s.answer)}</div>
 <div class="k">검색된 청크 — ${esc(s.chunk_doc)}</div><pre>${esc(s.chunk)}</pre>
 <div style="display:flex;gap:8px;margin-top:12px">${["답 있음","답 없음"].map((v,k)=>`<button class="${r.v===v?'on':''}" onclick="setv('${v}')">${k+1} ${v}</button>`).join('')}</div>
 <textarea rows="1" placeholder="메모(애매한 이유 등)" oninput="memo(this)">${esc(r.memo||'')}</textarea></div>`}
document.addEventListener('keydown',e=>{if(e.target.tagName==="TEXTAREA")return;if(e.key==="1")setv("답 있음");else if(e.key==="2")setv("답 없음");else if(e.key==="ArrowRight")go(1);else if(e.key==="ArrowLeft")go(-1)});
function download(){const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([JSON.stringify({tag:TAG,results:R},null,1)],{type:"application/json"}));a.download=`kappa_hit_${TAG}.json`;a.click()}
render();</script></body></html>"""


def tag() -> str:
    return hashlib.sha256((SEED + (RUN / "retrieval.jsonl").read_text(encoding="utf-8") + str(JUDGE_VERSION)).encode()).hexdigest()[:12]


def build() -> Path:
    s, t = sample(), tag()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "samples.json").write_text(json.dumps({"tag": t, "judge_version": JUDGE_VERSION, "run": RUN.name,
                                                  "samples": [{k: p[k] for k in ("pid", "q_id", "chunk_id", "rank", "is_hit", "kind")} for p in s]},
                                                 ensure_ascii=False, indent=1), encoding="utf-8")
    view = [{k: p[k] for k in ("pid", "question", "answer", "chunk", "chunk_doc")} for p in s]   # is_hit·kind는 화면에 넣지 않음
    (OUT / "review.html").write_text(TEMPLATE.replace("__ITEMS__", json.dumps(view, ensure_ascii=False).replace("</", "<\\/")).replace("__TAG__", t),
                                     encoding="utf-8")
    print(OUT / "review.html", len(s), dict(collections.Counter(p["kind"] for p in s)), "tag", t)
    return OUT / "review.html"


def cohen_kappa(a: list[bool], b: list[bool]) -> float:
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return 1.0 if pe == 1 else (po - pe) / (1 - pe)


def score(path: Path) -> dict:
    res = json.loads(path.read_text(encoding="utf-8"))
    meta = json.loads((OUT / "samples.json").read_text(encoding="utf-8"))
    if res["tag"] != meta["tag"]:
        raise SystemExit("태그 불일치")
    items = {json.loads(l)["q_id"]: json.loads(l) for l in (ROOT / "data/evalset/evalset_v1.jsonl").read_text(encoding="utf-8").splitlines()}
    chunks = {c["chunk_id"]: c for c in map(json.loads, (ROOT / "data/index" / INDEX / "chunks.jsonl").read_text(encoding="utf-8").splitlines())}
    for s in meta["samples"]:          # 현재 판정 버전으로 다시 판정(표본의 is_hit는 표본을 뽑을 때의 버전)
        it, c = items[s["q_id"]], chunks[s["chunk_id"]]
        s["is_hit_sampled"] = s["is_hit"]
        s["is_hit"] = is_hit(RetrievedChunk(c["chunk_id"], c["doc_id"], c["text"]), it["doc_id"], it["evidence"], answer=it["answer"])
    rows = [(s, res["results"].get(s["pid"], {}).get("v")) for s in meta["samples"]]
    done = [(s, v) for s, v in rows if v]
    a, b = [s["is_hit"] for s, _ in done], [v == "답 있음" for _, v in done]
    cm = collections.Counter((x, y) for x, y in zip(a, b))
    out = {"tag": meta["tag"], "judge_version_sampled": meta["judge_version"], "judge_version": JUDGE_VERSION,
           "changed_by_judge": [s["pid"] for s in meta["samples"] if s["is_hit"] != s["is_hit_sampled"]], "n": len(done), "of": len(rows),
           "kappa": round(cohen_kappa(a, b), 4) if done else None, "agree": sum(x == y for x, y in zip(a, b)),
           "confusion": {"is_hit참·사람있음": cm[(True, True)], "is_hit참·사람없음": cm[(True, False)],
                         "is_hit거짓·사람있음": cm[(False, True)], "is_hit거짓·사람없음": cm[(False, False)]},
           "disagree": [{"pid": s["pid"], "q_id": s["q_id"], "kind": s["kind"], "is_hit": s["is_hit"], "human": v,
                         "memo": res["results"][s["pid"]].get("memo", "")} for s, v in done if s["is_hit"] != (v == "답 있음")]}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return out


if __name__ == "__main__":
    build() if sys.argv[1] == "build" else score(Path(sys.argv[2]))
