"""합성 질문 220개 사람 전수 검수 화면(R-059). 원문이 들어가므로 화면·결과 파일은 커밋하지 않는다.

    .venv/bin/python scripts/synth_review.py build TAG                 # data/evalset/work/synth/<TAG>/review.html
    .venv/bin/python scripts/synth_review.py score TAG <내려받은 synth_review_<TAG>.json>

화면: 한 장에 한 문항. 질문(재작성이면 원래 질문도)·참고 답·근거·발췌(근거 줄 강조). 무답 질문은 문서 전체 보기와 검색 상자.
판정: 통과 / 고쳐서 통과(질문·답 고친 값 저장) / 탈락, 메모. 단축키 1·2·3, ←·→.
"""
from __future__ import annotations

import collections
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("sq", ROOT / "scripts" / "synth_questions.py")
sq = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(sq)

TEMPLATE = r"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>합성 질문 검수</title><style>
body{margin:0;font-family:-apple-system,"Apple SD Gothic Neo",sans-serif;background:#f6f7f9;color:#1d1d1f}
.wrap{max-width:1000px;margin:0 auto;padding:16px}.bar{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:10px}
.card{background:#fff;border:1px solid #dde1e6;border-radius:10px;padding:14px 16px;margin-bottom:10px}
.k{font-size:12px;color:#666;margin-bottom:3px}.tag{display:inline-block;font-size:12px;padding:2px 8px;border-radius:10px;background:#e8eaf6;margin-right:6px}
textarea{width:100%;box-sizing:border-box;font-size:15px;line-height:1.5;padding:6px;border:1px solid #ccd;border-radius:6px;resize:vertical}
.orig{font-size:13px;color:#777;margin-top:4px}.ev{background:#fff8e1;border-left:3px solid #ffb300;padding:6px 8px;white-space:pre-wrap;font-size:14px}
pre{white-space:pre-wrap;font-family:inherit;font-size:13px;line-height:1.6;max-height:420px;overflow:auto;margin:0;background:#fafafa;padding:8px;border-radius:6px}
mark{background:#ffe082}mark.s{background:#b3e5fc}button{font-size:14px;padding:7px 12px;border-radius:8px;border:1px solid #aaa;background:#fff;cursor:pointer}
button.on{background:#1565c0;color:#fff;border-color:#1565c0}.tip{font-size:13px;background:#fff8e1;border:1px solid #ffe082;border-radius:8px;padding:9px 11px;line-height:1.6;margin-bottom:10px}
input[type=search]{font-size:14px;padding:5px 8px;width:260px}</style></head><body><div class="wrap">
<div class="tip">문항마다 <b>질문이 자연스럽고, 참고 답이 근거·발췌와 맞고, 답이 하나로 정해지는지</b> 봅니다.
무답 질문은 <b>문서 전체에서 정말 답이 없는지</b> 검색 상자로 확인하세요(같은 기관의 다른 규정에 있을 수도 있다면 메모).
고칠 곳이 있으면 질문·답 칸을 직접 고치고 '고쳐서 통과'. 단축키: 1 통과 · 2 고쳐서 통과 · 3 탈락 · ←/→ 이동. 자주 '결과 내려받기'를 눌러 두세요.</div>
<div class="bar"><button onclick="go(-1)">← 이전</button><b id="pos"></b><button onclick="go(1)">다음 →</button>
<button onclick="nextTodo()">다음 미검수</button><span id="prog"></span><span style="flex:1"></span><button onclick="download()">결과 내려받기</button></div>
<div id="main"></div></div><script>
const S=__ITEMS__,D=__DOCS__,TAG="__TAG__",KEY="synth-"+TAG;let R={},i=0;try{R=JSON.parse(localStorage.getItem(KEY)||"{}")}catch(e){}
const esc=s=>(s||"").replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));
const save=()=>{try{localStorage.setItem(KEY,JSON.stringify(R))}catch(e){}};
function hlText(t,ev,q){let h=esc(t);if(ev){const e=esc(ev);h=h.split(e).join('<mark>'+e+'</mark>')}
 if(q&&q.length>=2){const e=esc(q).replace(/[.*+?^${}()|[\]\\]/g,'\\$&');h=h.replace(new RegExp(e,'g'),m=>'<mark class="s">'+m+'</mark>')}return h}
function setv(v){const s=S[i];R[s.id]={...(R[s.id]||{}),v:v,question:document.getElementById('q').value,answer:document.getElementById('a').value};save();render();if(v!=="고쳐서 통과")setTimeout(()=>go(1),120)}
function memo(el){const s=S[i];R[s.id]={...(R[s.id]||{}),memo:el.value};save()}
function go(d){i=Math.max(0,Math.min(S.length-1,i+d));render();window.scrollTo(0,0)}
function nextTodo(){for(let k=1;k<=S.length;k++){const j=(i+k)%S.length;if(!(R[S[j].id]&&R[S[j].id].v)){i=j;render();return}}}
let full=false,qs="";
function render(){const s=S[i],r=R[s.id]||{};const doc=D[s.doc_id];
 document.getElementById('pos').textContent=`${i+1} / ${S.length}`;
 document.getElementById('prog').textContent=`검수 ${S.filter(x=>R[x.id]&&R[x.id].v).length}건`;
 const body=full||s.qtype==="unanswerable"&&full?doc.text:s.excerpt;
 document.getElementById('main').innerHTML=`<div class="card"><span class="tag">${s.qtype==="table"?"표":s.qtype==="fact"?"사실":"무답"}</span>${s.rewritten?'<span class="tag">재작성</span>':''}<span class="k">${esc(doc.org)} · ${esc(doc.title)}</span>
 <div class="k" style="margin-top:8px">질문</div><textarea id="q" rows="2">${esc(r.question??s.question)}</textarea>${s.rewritten?`<div class="orig">원래 질문: ${esc(s.question_orig)}</div>`:''}
 <div class="k" style="margin-top:8px">참고 답</div><textarea id="a" rows="2">${esc(r.answer??s.answer)}</textarea>
 ${s.evidence?`<div class="k" style="margin-top:8px">근거(발췌 속 줄)</div><div class="ev">${esc(s.evidence)}</div>`:''}
 <div style="display:flex;gap:8px;margin-top:12px">${["통과","고쳐서 통과","탈락"].map((v,k)=>`<button class="${r.v===v?'on':''}" onclick="setv('${v}')">${k+1} ${v}</button>`).join('')}</div>
 <textarea rows="1" style="margin-top:8px;font-size:13px" placeholder="메모(탈락·수정 이유)" oninput="memo(this)">${esc(r.memo||'')}</textarea></div>
 <div class="card"><div class="bar"><b>${full?'문서 전체':'발췌'}</b><button onclick="full=!full;render()">${full?'발췌만 보기':'문서 전체 보기'}</button>
 <input type="search" placeholder="문서에서 찾기" value="${esc(qs)}" oninput="qs=this.value;full=true;draw()"><span id="hits" class="k"></span></div><pre id="txt"></pre></div>`;draw()}
function draw(){const s=S[i],doc=D[s.doc_id],t=full?doc.text:s.excerpt;document.getElementById('txt').innerHTML=hlText(t,s.evidence,qs);
 const n=qs.length>=2?(t.split(qs).length-1):0;document.getElementById('hits').textContent=qs.length>=2?`${n}곳`:'';
 const m=document.querySelector('#txt mark');if(m)m.scrollIntoView({block:'center'})}
document.addEventListener('keydown',e=>{if(e.target.tagName==="TEXTAREA"||e.target.tagName==="INPUT")return;
 if(e.key==="1")setv("통과");else if(e.key==="2")setv("고쳐서 통과");else if(e.key==="3")setv("탈락");else if(e.key==="ArrowRight")go(1);else if(e.key==="ArrowLeft")go(-1)});
function download(){const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([JSON.stringify({tag:TAG,results:R},null,1)],{type:"application/json"}));a.download=`synth_review_${TAG}.json`;a.click()}
render();</script></body></html>"""


def build(tag: str) -> Path:
    out = sq.OUT / tag
    sel = [json.loads(l) for l in (out / "selected_rw.jsonl").read_text(encoding="utf-8").splitlines()]
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    segs = {}
    for l in map(json.loads, (out / "batch_input.jsonl").read_text(encoding="utf-8").splitlines()):
        segs[l["custom_id"]] = l["body"]["input"][1]["content"].split("[발췌]\n", 1)[1].rsplit("\n\n[요청]", 1)[0]
    texts = sq.doc_texts(plan["index_hash"])
    titles = {r["doc_id"]: (r["org"], r["title"]) for r in sq.indexer.manifest_rows()}
    items = [{"id": x["cand_id"], "doc_id": x["doc_id"], "qtype": x["qtype"], "question": x["question"], "answer": x["answer"],
              "evidence": x["evidence"], "rewritten": "question_orig" in x, "question_orig": x.get("question_orig", ""),
              "excerpt": segs[x["doc_id"]]} for x in sel]
    docs = {d: {"org": titles[d][0], "title": titles[d][1], "text": texts[d]} for d in {x["doc_id"] for x in sel}}
    js = lambda o: json.dumps(o, ensure_ascii=False).replace("</", "<\\/")
    (out / "review.html").write_text(TEMPLATE.replace("__ITEMS__", js(items)).replace("__DOCS__", js(docs)).replace("__TAG__", tag),
                                     encoding="utf-8")
    print(out / "review.html", len(items), "문항", dict(collections.Counter(x["qtype"] for x in items)),
          "| 재작성", sum(x["rewritten"] for x in items), "| 크기", (out / "review.html").stat().st_size // 1024, "KB")
    return out / "review.html"


def score(tag: str, path: Path) -> dict:
    res = json.loads(path.read_text(encoding="utf-8"))
    if res.get("tag") != tag:
        raise SystemExit(f"태그 불일치: {res.get('tag')}")
    sel = [json.loads(l) for l in (sq.OUT / tag / "selected_rw.jsonl").read_text(encoding="utf-8").splitlines()]
    r = res["results"]
    v = lambda x: (r.get(x["cand_id"]) or {}).get("v")
    out = {"tag": tag, "n": len(sel), "answered": sum(1 for x in sel if v(x)),
           "counts": dict(collections.Counter(v(x) or "미검수" for x in sel)),
           "by_qtype": {t: dict(collections.Counter(v(x) or "미검수" for x in sel if x["qtype"] == t)) for t in ("table", "fact", "unanswerable")}}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return out


if __name__ == "__main__":
    cmd, *a = sys.argv[1:]
    build(a[0]) if cmd == "build" else score(a[0], Path(a[1]))
