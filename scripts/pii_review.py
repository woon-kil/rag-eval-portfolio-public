"""PII 마스킹 사람 검수 표본 50건(P2 성공 기준, R-064).

    .venv/bin/python scripts/pii_review.py build <index_hash>      # data/evalset/work/pii/<index_hash>/review.html
    .venv/bin/python scripts/pii_review.py score <index_hash> <내려받은 pii_review_<hash>.json>

표본(검수 전에 규칙 고정): ① 마스킹 태그가 들어간 청크 전부(과잉·잘못 마스킹 확인) ② 나머지는 PII가 나올 법한
청크(성명·연락처·전화·주민·계좌·이메일·주소·생년월일 낱말, '@', 숫자-숫자 형태)에서 index_hash로 시드한 난수로 뽑아
50건을 채운다(누락 확인). 청크 원문이 들어가므로 화면 파일은 커밋하지 않는다(data/evalset/work/).
"""
from __future__ import annotations

import hashlib
import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
N = 50
TAGS = re.compile(r"\[(?:주민번호|이메일|전화번호|이름|계좌번호)\]")
RISK = re.compile(r"성\s*명|연락처|전화|휴대|주민|계좌|이메일|e-?mail|주\s*소|생년월일|@|\d{2,4}-\d{3,4}", re.I)


def sample(chunks: list[dict], seed: str) -> list[dict]:
    tagged = [c for c in chunks if TAGS.search(c["text"])]
    risky = [c for c in chunks if not TAGS.search(c["text"]) and RISK.search(c["text"])]
    rng = random.Random(seed)
    rng.shuffle(risky)
    picked = tagged[:N] + risky[: max(0, N - len(tagged))]
    return [{"sid": f"s{n:02d}", "chunk_id": c["chunk_id"], "doc_id": c["doc_id"],
             "kind": "마스킹됨" if TAGS.search(c["text"]) else "누락 확인", "text": c["text"]} for n, c in enumerate(picked, 1)]


TEMPLATE = """<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>PII 마스킹 검수</title><style>
body{margin:0;font-family:-apple-system,"Apple SD Gothic Neo",sans-serif;background:#f6f7f9;color:#1d1d1f}
.wrap{max-width:980px;margin:0 auto;padding:18px}.card{background:#fff;border:1px solid #dde1e6;border-radius:10px;padding:14px 16px;margin-bottom:12px}
pre{white-space:pre-wrap;font-family:inherit;line-height:1.7;font-size:14px;margin:0}mark{background:#ffe082;padding:0 2px;border-radius:3px}
.risk{background:#e3f2fd}.btns{display:flex;gap:8px;margin-top:10px}button{font-size:14px;padding:7px 12px;border-radius:8px;border:1px solid #aaa;background:#fff;cursor:pointer}
button.on{background:#1565c0;color:#fff;border-color:#1565c0}.tip{font-size:13px;background:#fff8e1;border:1px solid #ffe082;border-radius:8px;padding:9px 11px;line-height:1.6;margin-bottom:12px}
.top{display:flex;justify-content:space-between;align-items:center;margin-bottom:10px}textarea{width:100%;box-sizing:border-box;margin-top:6px;font-size:13px}
.k{font-size:12px;color:#555}</style></head><body><div class="wrap">
<div class="top"><b id="prog"></b><button onclick="download()">결과 내려받기</button></div>
<div class="tip">문서 청크 50개입니다. <mark>[전화번호]</mark>처럼 노란 표시는 이미 마스킹된 곳, <span class="risk">파란 표시</span>는 개인정보가 나올 법한 낱말입니다.
각 청크에서 <b>가려지지 않은 개인정보(실제 사람 이름·주민번호·휴대폰/개인 전화·개인 이메일·계좌번호·집 주소)</b>가 남았으면 '누락 있음', 개인정보가 아닌데 가려졌으면 '과잉', 둘 다 아니면 '문제 없음'.
빈 양식의 칸 이름(성명, 연락처 등)만 있고 값이 비어 있으면 '문제 없음'입니다.</div>
<div id="list"></div></div><script>
const S=__SAMPLES__,TAG="__TAG__",KEY="pii-"+TAG;let R={};try{R=JSON.parse(localStorage.getItem(KEY)||"{}")}catch(e){}
const esc=s=>s.replace(/[&<>]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));
function hl(t){return esc(t).replace(/\\[(주민번호|이메일|전화번호|이름|계좌번호)\\]/g,'<mark>[$1]</mark>').replace(/(성\\s*명|연락처|전화|휴대|주민|계좌|이메일|주\\s*소|생년월일|@)/g,'<span class="risk">$1</span>')}
function save(){try{localStorage.setItem(KEY,JSON.stringify(R))}catch(e){}}
function set(id,v){R[id]={...(R[id]||{}),v:v};save();render()}
function memo(id,el){R[id]={...(R[id]||{}),memo:el.value};save()}
function render(){document.getElementById("list").innerHTML=S.map((s,i)=>{const r=R[s.sid]||{};return `<div class="card"><div class="k">${i+1}. ${s.kind} · ${s.doc_id}</div><pre>${hl(s.text)}</pre><div class="btns">${["문제 없음","누락 있음","과잉"].map(v=>`<button class="${r.v===v?"on":""}" onclick="set('${s.sid}','${v}')">${v}</button>`).join("")}</div><textarea rows="1" placeholder="메모(누락·과잉이면 무엇인지)" oninput="memo('${s.sid}',this)">${esc(r.memo||"")}</textarea></div>`}).join("");
document.getElementById("prog").textContent=`${S.filter(s=>R[s.sid]&&R[s.sid].v).length}/${S.length} 완료`}
function download(){const a=document.createElement("a");a.href=URL.createObjectURL(new Blob([JSON.stringify({tag:TAG,results:R},null,1)],{type:"application/json"}));a.download=`pii_review_${TAG}.json`;a.click()}
render();</script></body></html>"""


def build(h: str) -> Path:
    chunks = [json.loads(l) for l in (ROOT / "data" / "index" / h / "chunks.jsonl").read_text(encoding="utf-8").splitlines()]
    s = sample(chunks, h)
    out = ROOT / "data" / "evalset" / "work" / "pii" / h
    out.mkdir(parents=True, exist_ok=True)
    (out / "samples.json").write_text(json.dumps({"index_hash": h, "rule": __doc__.split("표본")[1].split("청크 원문")[0].strip(),
                                                  "samples": [{k: v for k, v in x.items() if k != "text"} for x in s]},
                                                 ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "review.html").write_text(TEMPLATE.replace("__SAMPLES__", json.dumps(s, ensure_ascii=False).replace("</", "<\\/")).replace("__TAG__", h),
                                     encoding="utf-8")
    print(out / "review.html", len(s), "건 | 마스킹됨", sum(x["kind"] == "마스킹됨" for x in s))
    return out


def score(h: str, path: Path) -> dict:
    res = json.loads(path.read_text(encoding="utf-8"))
    if res.get("tag") != h:
        raise SystemExit(f"태그 불일치: {res.get('tag')}")
    samples = json.loads((ROOT / "data/evalset/work/pii" / h / "samples.json").read_text(encoding="utf-8"))["samples"]
    r = res["results"]
    out = {"index_hash": h, "n": len(samples), "answered": sum(1 for s in samples if (r.get(s["sid"]) or {}).get("v")),
           "counts": {v: sum((r.get(s["sid"]) or {}).get("v") == v for s in samples) for v in ("문제 없음", "누락 있음", "과잉")},
           "issues": [{"sid": s["sid"], "chunk_id": s["chunk_id"], "v": r[s["sid"]]["v"], "memo": r[s["sid"]].get("memo", "")}
                      for s in samples if (r.get(s["sid"]) or {}).get("v") in ("누락 있음", "과잉")]}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return out


if __name__ == "__main__":
    cmd, *a = sys.argv[1:]
    build(a[0]) if cmd == "build" else score(a[0], Path(a[1]))
