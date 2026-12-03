"""한 번에 답 합성 후보 검수 화면(P6, P-015·R-151). 두 단계 검수 화면 틀을 글자만 바꿔 씀.

    PYTHONPATH=src .venv/bin/python scripts/v2_onehop_review.py build TAG   # data/v2/work/onehop/review/index.html (원문 포함, 커밋 안 함)
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import v2_twohop_write as TW  # noqa: E402
import review_triage as RT  # noqa: E402
TW.INDEX = ROOT / "data/index/9c6962076c81"

TEMPLATE = ROOT / "scripts/twohop_review_template.html"
WORK = ROOT / "data/v2/work/onehop"

# 사람 지적으로 Claude가 근거를 바로잡은 문항: 원문 줄이 들어 있어 작업 폴더에 둔다(커밋 안 함)
OVR_PATH = WORK / "overrides.json"
# P-016 안전장치: 표본에서 고침·버림이 나오면 표시 없는 문항도 전부 사람이 봄(사람 판정 기록을 보고 Claude가 켬)
ESC_PATH = WORK / "escalate.json"
ESCALATE = json.loads(ESC_PATH.read_text(encoding="utf-8")).get("on", False) if ESC_PATH.exists() else False
OVERRIDE = json.loads(OVR_PATH.read_text(encoding="utf-8")) if OVR_PATH.exists() else {}

CRIT = """<h1>한 번에 답 합성 질문 검수</h1>
<div class="card todo"><b>할 일:</b> 다른 AI 모델(gpt-6.1-sol)이 v2에서 새로 들어온 규정으로 만든 질문 가운데 사람이 봐야 할 문항마다 <b>근거 줄 → 질문·답</b>을 읽고 <b>맞음 / 고침 / 버림</b> 중 하나를 누르세요. 고침이면 질문·답을 직접 고친 뒤 저장합니다. 나머지는 자동 검사만으로 채택 후보가 되며, 표본에서 고침·버림이 나오면 그 나머지도 다시 보여 드립니다. 맞음·고침과 자동 채택 후보 가운데 24개를 평가셋에 씁니다(표·본문, 기관이 고르게 섞이도록 정해 둔 규칙으로 Claude가 고르고 결과를 알려 드림).</div>
<details class="crit"><summary><b>맞음·고침·버림을 고르는 기준 (펼쳐 보기)</b></summary><div class="cbody">
<p>이 문항은 "규정 한 곳만 찾으면 답이 나오는 질문"(한 번에 답)입니다. v2에서 참조 따라가기를 넣어도 이런 평범한 질문의 검색이 나빠지지 않는지 잽니다. 결과는 사람 작성·v1 문항과 나눠서 보고합니다.</p>
<h3 class="y">맞음 — 세 가지가 모두 그렇다</h3>
<ul><li><b>답 위치:</b> 답이 ① 근거 줄 한 줄로 확인된다(표라면 행 하나).</li>
<li><b>답 정확:</b> 답이 근거 줄과 맞고, 조건·예외가 빠지지 않았다. 예외가 여러 개면 "등"으로 묶지 않고 모두 적었다.</li>
<li><b>자연스러움:</b> 실제 직원이 물을 법한 말이다. 기관 이름이 있다. 답이 하나로 정해진다.</li></ul>
<h3 class="f">고침 — 조금만 손보면 맞음이 된다</h3>
<ul><li>예: 답에 단위·조건이 빠짐, 질문이 근거 줄보다 범위가 넓음, 말투가 어색함.</li>
<li>고친 글은 그대로 평가셋에 들어갑니다. 출처는 '합성·사람 고침'으로 남습니다.</li></ul>
<h3 class="n">버림 — 고치기 어렵다</h3>
<ul><li>예: 답이 근거 줄에 없거나 틀림, 같은 규정의 다른 곳에도 다른 답이 있어 하나로 안 정해짐, 직원이 묻지 않을 질문(조문 번호·서식 번호 맞히기 등).</li></ul>
<h3>경계 사례</h3>
<ul><li>표의 한 행이 근거이고 행 이름이 줄 안에 있다 → 괜찮음. 행 이름이 위쪽 병합 칸에만 있다 → 보조 줄 문항(P-012)이므로 메모에 적고 맞음·고침으로 판단.</li>
<li>근거가 다른 규정을 가리키는 문장이라 그 규정을 봐야 답이 완전하다 → 두 단계 성격이라 버림(한 번에 답 문항이 아님).</li></ul>
</div></details>"""


def data(tag: str) -> dict:
    L, T = TW.doc_lines(), TW.titles()
    C = [c for c in json.loads((WORK / f"synth/{tag}/candidates.json").read_text()) if not c["drop"]]
    keyed = {f"S{n:02d}": c for n, c in enumerate(C, 1)}
    def sec(c):
        ls = L[c["doc_id"]]
        return RT.section_of(ls, [j for j, x in enumerate(ls) if TW.norm(x) == TW.norm(c["evidence"])][0])
    for k, o in OVERRIDE.items():           # 사람 지적으로 Claude가 근거를 바로잡은 문항(원래 값은 orig_*로 남김)
        c = keyed[k]
        c.setdefault("orig", {"evidence": c["evidence"], "question": c["question"], "answer": c["answer"]})
        c.update({x: o[x] for x in ("evidence", "question", "answer")})
    F = {k: RT.flags(c["evidence"], c["question"], c["answer"], sec(c)) for k, c in keyed.items()}
    for k in OVERRIDE:
        F[k] = F[k] + ["Claude 수정안(근거 바꿈)"]
    must, sample, auto = RT.split(F, 20261202)
    (WORK / f"synth/{tag}/triage.json").write_text(json.dumps({"rule": "P-016", "seed": 20261202, "must": must, "sample": sample,
        "auto_only": auto, "flags": F}, ensure_ascii=False, indent=1), encoding="utf-8")
    out, docs = [], {}
    for key, c in keyed.items():
        if key in auto and not ESCALATE:
            continue
        lines = L[c["doc_id"]]
        hit = [j for j, x in enumerate(lines) if TW.norm(x) == TW.norm(c["evidence"])]
        if not hit:
            raise SystemExit(f"근거 줄을 문서에서 못 찾음: {c['doc_id']}")
        why = "사람 확인 이유: " + "·".join(F[key]) if F[key] else "무작위 표본(표시 없음): 자동 검사가 맞는지 확인"
        if key in auto:
            why = "표본에서 고침이 나와 전수 확인(P-016): 표시 없음"
        if key in OVERRIDE:
            why += " — " + OVERRIDE[key]["note"]
        out.append({"key": key, "doc_id": c["doc_id"], "kind": "합성 · " + ("표" if c["qtype"] == "table" else "본문"),
                    "org": c["org"], "src_title": "", "src_line": "", "src_doc": "", "src_i": -1,
                    "tgt_title": T[c["doc_id"]][1], "tgt_line": lines[hit[0]], "tgt_doc": c["doc_id"], "tgt_i": hit[0],
                    "q": c["question"], "answer": c["answer"], "note": why})
        docs[c["doc_id"]] = lines
    return {"items": out, "skips": [], "docs": docs}


def build(tag: str) -> Path:
    s = TEMPLATE.read_text(encoding="utf-8")
    a, b = s.index("<h1>"), s.index("</div></details>", s.index('<details class="crit">')) + len("</div></details>")
    s = s[:a] + CRIT + s[b:]
    a = s.index('<div class="card"><b>건너뛰기 권장 쌍</b>')
    s = s[:a] + s[s.index('<div id="skips"></div></div>') + len('<div id="skips"></div></div>'):]
    s = s.replace("<title>두 단계 질문 초안 검수</title>", "<title>한 번에 답 합성 질문 검수</title>")
    s = s.replace(s[s.index('<div class="lab">① 출발 줄'):s.index('<div class="lab">② 대상 줄')], "")
    s = s.replace("② 대상 줄 <small>${esc(it.tgt_title)} · 답이 있어야 하는 줄</small>", "① 근거 줄 <small>${esc(it.tgt_title)} · 답이 있어야 하는 줄</small>")
    s = s.replace("<summary>대상 규정 원문 펼쳐 보기 (대상 줄 노란색)</summary>", "<summary>규정 원문 펼쳐 보기 (근거 줄 노란색)</summary>")
    s = s.replace('<div class="lab">③ 질문</div>', '<div class="lab">② 질문</div>').replace('<div class="lab">④ 답</div>', '<div class="lab">③ 답</div>')
    s = s.replace("['출발 줄과 주제가 안 이어짐','답이 대상 줄에 없거나 틀림','답이 출발 규정에 이미 있음','질문이 부자연스러움(고치기 어려움)','기타']",
                  "['답이 근거 줄에 없거나 틀림','답이 하나로 안 정해짐','다른 규정을 봐야 답이 완전함','질문이 부자연스러움(고치기 어려움)','기타']")
    s = s.replace("render();renderSkips();", "render();")
    s = s.replace("/*DATA*/", json.dumps(data(tag), ensure_ascii=False).replace("</", "<\\/"))
    for must in ("한 번에 답 합성 질문 검수", "① 근거 줄", "답이 하나로 안 정해짐"):
        assert must in s, must
    assert "① 출발 줄" not in s and "renderSkips()" not in s.replace("function renderSkips()", "")
    out = WORK / "review/index.html"
    out.parent.mkdir(exist_ok=True)
    out.write_text(s, encoding="utf-8")
    return out


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "build":
        o = build(sys.argv[2])
        print(o.relative_to(ROOT), f"{o.stat().st_size / 1e3:.0f} KB")
    else:
        print(__doc__)
