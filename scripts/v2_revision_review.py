"""개정 추적 문항 Claude 초안 검수 화면(P6, R-149). 두 단계 검수 화면 틀을 글자만 바꿔 씀.

    PYTHONPATH=src .venv/bin/python scripts/v2_revision_review.py build   # data/v2/work/revision/review/index.html (원문 포함, 커밋 안 함)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from v2_revision_draft import items, titles, doc_lines  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "scripts/twohop_review_template.html"
WORK = ROOT / "data/v2/work/revision"

CRIT = """<h1>개정 추적 질문 초안 검수</h1>
<div class="card todo"><b>할 일:</b> Claude가 쓴 질문마다 <b>바뀐 내용 → 현재 판 근거 줄 → 질문·답</b>을 읽고 <b>맞음 / 고침 / 버림</b> 중 하나를 누르세요. 고침이면 질문·답을 직접 고친 뒤 저장합니다.</div>
<details class="crit"><summary><b>맞음·고침·버림을 고르는 기준 (펼쳐 보기)</b></summary><div class="cbody">
<p>이 문항은 "규정이 개정돼 값이 바뀐 조문을 묻는 질문"(개정 추적 질문)입니다. 시스템이 <b>지금 판</b> 내용으로 답하는지, 옛 값을 말하지 않는지를 잽니다. 결과는 사람 작성·합성 문항과 나눠서 보고합니다.</p>
<h3 class="y">맞음 — 네 가지가 모두 그렇다</h3>
<ul><li><b>바뀐 곳을 묻는다:</b> 질문이 ①에 적힌 바뀐 내용(옛 값 → 지금 값)을 겨냥한다.</li>
<li><b>답 위치:</b> 답이 ② 현재 판 근거 줄 한 줄로 확인된다.</li>
<li><b>답 정확:</b> 답이 지금 판 값과 맞고(옛 값 아님), 조건·예외가 빠지지 않았다.</li>
<li><b>자연스러움:</b> 실제 직원이 물을 법한 말이다. 기관 이름이 있다. ("예전엔 ○였다던데"처럼 옛 값을 꺼내는 질문도 괜찮음 — 옛 값에 끌려가는지 보려는 의도)</li></ul>
<h3 class="f">고침 — 조금만 손보면 맞음이 된다</h3>
<ul><li>예: 답에 조건이 빠짐("20일" → "20일, 3회까지 분할"), 질문에 쓴 말이 근거 줄과 범위가 다름("계약직" ↔ 줄은 "기간제 근로자"), 말투가 어색함.</li>
<li>고친 글은 그대로 평가셋에 들어갑니다. 출처는 'Claude 초안·사람 고침'으로 남습니다.</li></ul>
<h3 class="n">버림 — 고치기 어렵다</h3>
<ul><li>예: ①의 바뀐 내용이 실제로는 의미 변화가 아님(표기만 바뀜), 근거 줄이 질문에 답하지 못함, 지금 판 근거 줄에 옛 값도 함께 있어 옛 값으로 답해도 맞게 보임.</li></ul>
<h3>경계 사례</h3>
<ul><li>새로 생긴 조항(옛 판에는 없음)을 묻는 질문 → 괜찮음. 옛 판 기준으로는 "규정 없음"이 답이 되므로, 시스템이 옛 판을 보면 틀린다.</li>
<li>숫자가 사라진 개정(예: "7일 전" → "월 단위 공지") → 괜찮음. 답은 "기한 없어짐, 대신 ○○"처럼 지금 판 내용을 적는다.</li></ul>
</div></details>"""


def data(src: Path, kind: str) -> dict:
    I, T, L = items(), titles(), doc_lines()
    D = [d for d in json.loads(src.read_text()) if not d.get("drop")]
    out, docs = [], {}
    for d in D:
        it = I[d["rid"]]
        org, title = T[d["doc"]]
        out.append({"key": d["rid"], "kind": kind, "org": org, "src_title": f"시행 {it['prev_eff']} → {it['cur_eff']}",
                    "src_line": f"옛 판: {d['old_value']}", "src_doc": "", "src_i": -1,
                    "tgt_title": title, "tgt_line": L[d["doc"]][d["line"]], "tgt_doc": d["doc"], "tgt_i": d["line"],
                    "q": d["q"], "answer": d["answer"], "note": "",
                    "old_text": it["prev_text"], "new_text": it["cur_text"], "old_key": d.get("old_key", "")})
        docs[d["doc"]] = L[d["doc"]]
    out.sort(key=lambda x: x["key"])
    return {"items": out, "skips": [], "docs": docs}


def build(synth: str | None = None) -> Path:
    src, kind, out = WORK / "drafts.json", "개정 추적", WORK / "review/index.html"
    if synth:
        src, kind, out = WORK / f"synth/{synth}/candidates.json", "합성(gpt-6.1-sol)", WORK / "synth_review/index.html"
    s = TEMPLATE.read_text(encoding="utf-8")
    a, b = s.index("<h1>"), s.index("</div></details>", s.index("<details class=\"crit\">")) + len("</div></details>")
    s = s[:a] + CRIT + s[b:]
    a = s.index('<div class="card"><b>건너뛰기 권장 쌍</b>')
    s = s[:a] + s[s.index('<div id="skips"></div></div>') + len('<div id="skips"></div></div>'):]
    s = s.replace("<title>두 단계 질문 초안 검수</title>", "<title>개정 추적 질문 초안 검수</title>")
    old_src = s[s.index('<div class="lab">① 출발 줄'):s.index('<div class="lab">② 대상 줄')]
    s = s.replace(old_src, '<div class="lab">① 바뀐 내용 <small>${esc(it.src_title)}</small></div><div class="line">${esc(it.src_line)}</div><details class="full old"><summary>옛 판 조문 펼쳐 보기 (시행 ${esc(it.src_title.split(" → ")[0].replace("시행 ",""))}, 옛 값 노란색)</summary><div class="line" style="max-height:50vh">${mark(it.old_text,it.old_key)}</div></details><details class="full old"><summary>현재 판 같은 조문 펼쳐 보기 (비교용)</summary><div class="line" style="max-height:50vh">${esc(it.new_text)}</div></details>\n  ')
    s = s.replace("② 대상 줄 <small>${esc(it.tgt_title)} · 답이 있어야 하는 줄</small>", "② 현재 판 근거 줄 <small>${esc(it.tgt_title)} · 답이 있어야 하는 줄</small>")
    s = s.replace("<summary>대상 규정 원문 펼쳐 보기 (대상 줄 노란색)</summary>", "<summary>현재 판 규정 원문 펼쳐 보기 (근거 줄 노란색)</summary>")
    s = s.replace("['출발 줄과 주제가 안 이어짐','답이 대상 줄에 없거나 틀림','답이 출발 규정에 이미 있음','질문이 부자연스러움(고치기 어려움)','기타']",
                  "['바뀐 내용이 실제 의미 변화가 아님','답이 근거 줄에 없거나 틀림','근거 줄에 옛 값도 있음','질문이 부자연스러움(고치기 어려움)','기타']")
    s = s.replace("render();renderSkips();", "render();").replace("render();renderSkips();$('saved')", "render();$('saved')")
    s = s.replace("function nav(m){", "function mark(t,k){const e=esc(t);if(!k)return e;const ek=esc(k);return e.split(ek).join('<mark>'+ek+'</mark>')}\nfunction nav(m){", 1)
    s = s.replace("querySelectorAll('details.full').forEach", "querySelectorAll('details.full:not(.old)').forEach", 1)
    assert "details.full:not(.old)" in s
    s = s.replace("#status{", "mark{background:var(--hl);color:inherit;font-weight:700}\n#status{", 1)
    assert "function mark(" in s
    if synth:
        s = s.replace("<h1>개정 추적 질문 초안 검수</h1>", "<h1>개정 추적 합성 질문 검수</h1>").replace("<title>개정 추적 질문 초안 검수</title>", "<title>개정 추적 합성 질문 검수</title>")
        s = s.replace("Claude가 쓴 질문마다", "다른 AI 모델(gpt-6.1-sol)이 만든 합성 질문 21개마다")
        s = s.replace("고침이면 질문·답을 직접 고친 뒤 저장합니다.</div>", "고침이면 질문·답을 직접 고친 뒤 저장합니다. 맞음·고침 가운데 12개를 평가셋에 씁니다(규정이 고르게 섞이도록 Claude가 고르고 결과를 알려 드림).</div>")
        s = s.replace("출처는 'Claude 초안·사람 고침'으로 남습니다.", "출처는 '합성·사람 고침'으로 남습니다.")
    s = s.replace("/*DATA*/", json.dumps(data(src, kind), ensure_ascii=False).replace("</", "<\\/"))
    for must in ("① 바뀐 내용", "현재 판 근거 줄", "개정 추적 합성 질문 검수" if synth else "개정 추적 질문 초안 검수", "근거 줄에 옛 값도 있음"):
        assert must in s, must
    assert "renderSkips()" not in s.replace("function renderSkips()", ""), "renderSkips call left"
    out.parent.mkdir(exist_ok=True)
    out.write_text(s, encoding="utf-8")
    return out


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "build":
        o = build(sys.argv[3] if len(sys.argv) > 3 and sys.argv[2] == "--synth" else None)
        print(o.relative_to(ROOT), f"{o.stat().st_size / 1e3:.0f} KB")
    else:
        print(__doc__)
