"""P10 평가셋 v3 문항 후보 검수 화면(로컬 파일, Chrome으로 엶). 자동 검사를 통과한 후보를 표본 없이 전부 보여 준다
(P10 성공 기준 '전 문항 사람 검수'). 답은 브라우저에 저장되고 '결과 내려받기'로 JSON을 받는다.

    PYTHONPATH=src .venv/bin/python scripts/v3_onehop_review.py build TAG   # data/v3/work/onehop/review/index.html (원문 포함, 커밋 안 함)

검색 결과는 보여 주지 않는다(문항이 검색 성적에 맞춰지지 않게).
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
import v2_twohop_write as TW  # noqa: E402

TW.INDEX = ROOT / "data/index/9c6962076c81"
WORK = ROOT / "data/v3/work/onehop"
CONTEXT = 12      # 근거 줄 앞뒤로 보여 줄 줄 수

GUIDE = """
<h1>평가셋 v3 문항 검수 (<span id="total"></span>문항)</h1>
<details class="guide"><summary><b>판정 기준·예·경계 사례 (눌러서 펼치기)</b> — 요약: 노란 근거 줄로 답이 하나로 확인되면 맞음, 조금 손보면 고침, 아니면 버림</summary>
<b>할 일 한 문장</b>: 문항마다 <b>노란 근거 줄</b>을 먼저 읽고, 그 줄로 <b>질문의 답이 하나로 확인되면 '맞음'</b>, 조금 손보면 되면 '고침'(질문·답을 직접 고침), 아니면 '버림'을 누르세요.
<div class="small">• 이 문항들은 다른 AI 모델(gpt-6.1-sol)이 평가셋 v2가 한 번도 쓰지 않은 규정 90개에서 하나씩 만든 '규정 한 곳만 찾으면 답이 나오는 질문'입니다. 맞음·고침은 모두 평가셋 v3에 들어가고, 미리 정한 규칙(문서 단위 무작위)으로 dev 추가분과 holdout v3로 나뉩니다. 회귀 감시가 이 문항들로 검색이 나빠졌는지를 봅니다.<br>
• 검색 결과는 일부러 보여 드리지 않습니다. 문항이 검색 성적에 맞춰지면 감시가 무뎌지기 때문입니다.</div>
<table><tr><th>판정</th><th>고르는 기준</th><th>예(지어낸 예)</th></tr>
<tr><td><b>맞음</b></td><td>세 가지가 모두 그렇다 ① 답이 근거 줄 한 줄(표라면 행 하나)로 확인됨 ② 답이 근거 줄과 맞고 조건·예외가 빠지지 않음 ③ 실제 직원이 물을 법한 말이고, 기관 이름이 있고, 답이 하나로 정해짐</td><td>근거 "출장 후 7일 이내 정산" → 질문 "A공단 출장비는 언제까지 정산?" 답 "출장 후 7일 이내"</td></tr>
<tr><td><b>고침</b></td><td>조금 손보면 맞음이 됨: 답에 단위·조건이 빠짐, 질문 범위가 근거보다 넓음, 말투가 어색함. <b>고친 글이 그대로 평가셋에 들어갑니다</b></td><td>답 "7일" → "출장 후 7일 이내"로 고침</td></tr>
<tr><td><b>버림</b></td><td>고치기 어려움: 답이 근거 줄에 없거나 틀림 / 같은 규정 다른 곳에 다른 답이 있어 하나로 안 정해짐 / 직원이 묻지 않을 질문(조문·서식 번호 맞히기, 표 머리글 칸 이름 묻기 등) / 근거가 '다른 규정에 따른다'라서 그 규정을 봐야 답이 완전함</td><td>질문 "A공단 여비규정 제5조의 제목은?" → 조문 번호 맞히기라 직원이 묻지 않을 질문, 버림</td></tr></table>
<div class="small" style="margin-top:6px"><b>경계 사례</b>: ① 표의 한 행이 근거이고 행 이름이 줄 안에 있음 → 괜찮음. 행 이름이 위쪽 병합 칸에만 있음 → 맞음·고침으로 판단하고 메모에 '보조 줄'. ② 질문에 기관 이름이 빠짐 → 고침(기관 이름 넣기). ③ 근거 줄 아래 위 맥락(회색)까지 읽어야 답이 맞는지 알 수 있음 → 그 맥락으로 판단하되 답은 근거 줄 내용이어야 함. 헷갈리면 고른 뒤 메모에 이유를 적어 주세요.</div></details>
"""

PAGE = """<!doctype html><html lang="ko"><head><meta charset="utf-8"><title>평가셋 v3 문항 검수</title><style>
body{font-family:-apple-system,"Apple SD Gothic Neo",sans-serif;max-width:1000px;margin:20px auto;padding:0 16px;color:#222;line-height:1.55}
h1{font-size:20px}.guide summary{cursor:pointer}.guide{background:#f6f7f9;border:1px solid #dde;border-radius:8px;padding:12px 16px;margin-bottom:14px}
.guide table{border-collapse:collapse;width:100%;font-size:14px}.guide td,.guide th{border-top:1px solid #dde;padding:6px;vertical-align:top;text-align:left}
.small{font-size:13px;color:#555}.card{border:1px solid #ccd;border-radius:8px;padding:14px 16px}.k{font-size:12px;color:#667;margin-top:10px}
.ctx{font-size:13px;white-space:pre-wrap;background:#fafafa;border:1px solid #eee;padding:6px 10px;max-height:340px;overflow:auto}
.ctx .ln{color:#999}.ctx .hit{background:#fff2a8;color:#000;display:block}
.q{font-size:17px;font-weight:600}.bar{display:flex;gap:10px;align-items:center;margin:10px 0}
button{margin:3px;padding:6px 12px;border:1px solid #99a;border-radius:6px;background:#fff;cursor:pointer;font-size:14px}
button.on{background:#2f5fd0;color:#fff;border-color:#2f5fd0}textarea,input,select{width:100%;margin-top:4px;font-size:14px;box-sizing:border-box}
</style></head><body>__GUIDE__
<div class="bar"><button onclick="go(-1)">◀ 이전</button><span id="pos"></span><button onclick="go(1)">다음 ▶</button>
<button onclick="nextTodo()">안 고른 다음 문항</button><span id="prog" class="small"></span><button onclick="download()">결과 내려받기(JSON)</button></div>
<div id="main"></div>
<p class="small">진행 내용은 이 브라우저에 자동 저장됩니다(같은 Chrome에서 다시 열면 이어서). 다 고르면 '결과 내려받기'를 누르고 알려 주세요. 키보드 ←/→ 이동.</p>
<script>
const S=__ITEMS__,TAG="__TAG__",KEY="v3rev-"+TAG,WHY=["답이 근거 줄에 없거나 틀림","답이 하나로 안 정해짐","직원이 묻지 않을 질문","다른 규정을 봐야 답이 완전함","기타"];
let R={},i=0;try{R=JSON.parse(localStorage.getItem(KEY)||"{}")}catch(e){}
document.getElementById('total').textContent=S.length;
const esc=s=>(s||"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const save=()=>{try{localStorage.setItem(KEY,JSON.stringify(R))}catch(e){}};
const done=x=>{const r=R[x.key];return r&&r.v&&(r.v!=='버림'||r.why)};
function put(k,v){const s=S[i];R[s.key]={...(R[s.key]||{}),[k]:v};if(k==='v'&&v==='고침'){R[s.key].q=R[s.key].q||s.fq||s.q;R[s.key].a=R[s.key].a||s.fa||s.a}save();render()}
function setf(k,el){R[S[i].key]={...(R[S[i].key]||{}),[k]:el.value};save();prog()}
function go(d){i=Math.max(0,Math.min(S.length-1,i+d));render();scrollTo(0,0)}
function nextTodo(){for(let d=1;d<=S.length;d++){const j=(i+d)%S.length;if(!done(S[j])){i=j;render();scrollTo(0,0);return}}}
function prog(){document.getElementById('prog').textContent=`고름 ${S.filter(done).length}/${S.length}`}
function render(){const s=S[i],r=R[s.key]||{};document.getElementById('pos').textContent=`${i+1} / ${S.length}`;prog();
 const ctx=s.ctx.map(c=>`<span class="${c.hit?'hit':''}"><span class="ln">${c.n}</span> ${esc(c.t)}</span>`).join('\\n');
 document.getElementById('main').innerHTML=`<div class="card"><div class="k">${esc(s.key)} · ${esc(s.org)} · ${esc(s.title)} · ${s.qtype==='table'?'표':'본문'} 문항</div>
 <div class="k">① 근거 줄(노란색)과 앞뒤 맥락</div><div class="ctx">${ctx}</div>
 <div class="k">② 질문</div><div class="q">${esc(s.q)}</div><div class="k">③ 답</div><div>${esc(s.a)}</div>
 <div class="k">판정</div><div>${['맞음','고침','버림'].map(v=>`<button class="${r.v===v?'on':''}" onclick="put('v','${v}')">${v}</button>`).join('')}</div>
 ${r.v==='고침'?`${s.fq||s.fa?'<div class="small">아래 칸은 다른 검토자가 제안한 고침으로 미리 채웠습니다. 그대로 두거나 고치세요.</div>':''}<div class="k">고친 질문</div><textarea rows="2" oninput="setf('q',this)">${esc(r.q)}</textarea><div class="k">고친 답</div><textarea rows="2" oninput="setf('a',this)">${esc(r.a)}</textarea>`:''}
 ${r.v==='버림'?`<div class="k">버리는 이유</div><div>${WHY.map(w=>`<button class="${r.why===w?'on':''}" onclick="put('why','${w}')">${w}</button>`).join('')}</div>`:''}
 <div class="k">메모</div><textarea rows="2" placeholder="헷갈린 이유, 보조 줄 등" oninput="setf('memo',this)">${esc(r.memo||'')}</textarea></div>`}
document.addEventListener('keydown',e=>{if(['TEXTAREA','INPUT'].includes(e.target.tagName))return;if(e.key==="ArrowRight")go(1);else if(e.key==="ArrowLeft")go(-1)});
function download(){const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([JSON.stringify({tag:TAG,results:R},null,1)],{type:"application/json"}));a.download=`v3_review_${TAG}.json`;a.click()}
render();</script></body></html>"""


def build(tag: str, only: list[str] | None = None, fixes: dict | None = None, name: str = "index.html") -> Path:
    """only: 보여 줄 키(P-025 사람 검수분), fixes: 키 → (고친 질문, 고친 답) 에이전트 제안(사람이 '고침'을 고를 때만 미리 채움)."""
    C = [c for c in json.loads((WORK / f"synth/{tag}/candidates.json").read_text(encoding="utf-8")) if not c["drop"]]
    L, T = TW.doc_lines(), TW.titles()
    items = []
    for n, c in enumerate(C, 1):
        lines = L[c["doc_id"]]
        hit = [j for j, x in enumerate(lines) if TW.norm(x) == TW.norm(c["evidence"])]
        if not hit:
            raise SystemExit(f"근거 줄을 문서에서 못 찾음: {c['doc_id']}")
        h = hit[0]
        ctx = [{"n": j + 1, "t": lines[j], "hit": j == h} for j in range(max(0, h - CONTEXT), min(len(lines), h + CONTEXT + 1))]
        items.append({"key": f"S{n:02d}", "doc_id": c["doc_id"], "org": c["org"], "title": T[c["doc_id"]][1], "qtype": c["qtype"],
                      "q": c["question"], "a": c["answer"], "ctx": ctx})
    if only is not None:
        items = [x for x in items if x["key"] in set(only)]
        for x in items:
            fq, fa = (fixes or {}).get(x["key"], ("", ""))
            x["fq"], x["fa"] = fq, fa
    keytag = hashlib.sha256((tag + json.dumps([x["key"] + x["doc_id"] for x in items])).encode()).hexdigest()[:12]
    html = (PAGE.replace("__GUIDE__", GUIDE).replace("__TAG__", keytag)
            .replace("__ITEMS__", json.dumps(items, ensure_ascii=False).replace("</", "<\\/")))
    out = WORK / "review" / name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    (WORK / "review/keys.json").write_text(json.dumps({"tag": tag, "keytag": keytag, "keys": {x["key"]: x["doc_id"] for x in items}},
                                                     ensure_ascii=False, indent=1), encoding="utf-8")
    print(out, len(items), "문항, keytag", keytag)
    return out


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "build":
        build(sys.argv[2])
    elif len(sys.argv) > 2 and sys.argv[1] == "build-human":
        # P-025: 에이전트의 고침·버림·애매 전부 + 맞음 표본 15만, 순서는 섞어 판정 종류를 짐작하지 못하게
        import random
        smp = json.loads((WORK / "review/sample.json").read_text(encoding="utf-8"))
        agent = json.loads((WORK / "review/agent.json").read_text(encoding="utf-8"))
        keys = smp["must"] + smp["sample"]
        fixes = {k: (agent[k].get("fix_q") or "", agent[k].get("fix_a") or "") for k in keys if agent[k].get("v") == "고침"}
        out = build(sys.argv[2], only=keys, fixes=fixes, name="human.html")
        html = out.read_text(encoding="utf-8")
        a = html.index("const S=") + 8
        b = html.index(',TAG="', a)
        its = json.loads(html[a:b].replace("<\\/", "</"))
        random.Random(f"{smp['seed']}:order").shuffle(its)
        out.write_text(html[:a] + json.dumps(its, ensure_ascii=False).replace("</", "<\\/") + html[b:], encoding="utf-8")
        print(out, len(its), "문항(순서 섞음)")
    else:
        raise SystemExit("사용: v3_onehop_review.py build TAG")
