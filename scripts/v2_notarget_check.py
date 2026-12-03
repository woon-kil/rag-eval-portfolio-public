"""참조 대상 없음 재료 사전 확인(P-017): 추출기 후보 참조를 사람이 예/아니오로 확인하는 화면.

    PYTHONPATH=src .venv/bin/python scripts/v2_notarget_check.py build   # data/v2/work/notarget/check/index.html (원문 포함, 커밋 안 함)

후보 규칙(화면 만들기 전 고정): refgraph 언급 중 ① 같은 기관 v2f 코퍼스에 대상 제목이 없음(끝말 규정·규칙·세칙·지침 무시),
② 출처 문장이 조문 본문(부칙·별지 아님)이고 폐지·개정·통합 문장이 아님, ③ 외부 법령 이름이 아님, ④ P5 사람 확인 표본에 없음.
서로 다른 (기관, 참조 이름) 중 시드 20261202로 기관이 고르게 15개.
"""
from __future__ import annotations

import collections
import json
import random
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import review_triage as RT  # noqa: E402
import v2_twohop_write as TW  # noqa: E402
TW.INDEX = ROOT / "data/index/9c6962076c81"

N, SEED = 15, 20261202
WORK = ROOT / "data/v2/work/notarget"
EXT = re.compile(r"법률|법 |법」|시행령|시행규칙|국가정보원|대통령령|부령|기획재정부|행정안전부")
DROP = re.compile(r"폐지|개정한다|으로 한다\.|통합")


def core(t: str) -> str:
    t = re.sub(r"[\s()「」『』｢｣·ㆍ]", "", t)
    return re.sub(r"(규정|규칙|세칙|지침|시행세칙|시행규칙|요령|기준)$", "", t)


def org4(o: str) -> str:
    return re.sub(r"\s", "", o)[:4]


def candidates() -> list[dict]:
    L, T = TW.doc_lines(), TW.titles()
    g = json.loads((ROOT / "data/v2/refgraph.json").read_text())
    sampled = {(x["org"], x["surface"]) for x in json.loads((ROOT / "plan/evidence/P5_ref_sample.json").read_text())["items"]}
    seen, out = set(), []
    for m in g["mentions"]:
        d = m["src_doc"]
        if d not in L or (m["org"], m["surface"]) in sampled or (m["org"], m["surface"]) in seen or EXT.search(m["surface"]):
            continue
        nm = {core(m["surface"]), core(m["name"])}
        titles = sorted({t for dd, (o, t) in T.items() if dd in L and org4(o) == org4(m["org"])})
        if any(core(t) in nm or any(x and (x in core(t) or core(t) in x) and len(core(t)) >= 3 for x in nm) for t in titles):
            continue
        s = re.sub(r"\s", "", m["surface"])
        good = [j for j, x in enumerate(L[d]) if s in re.sub(r"\s", "", x) and RT.section_of(L[d], j) == "조문" and not DROP.search(x)]
        if not good:
            continue
        seen.add((m["org"], m["surface"]))
        out.append({"org": m["org"], "src_doc": d, "src_title": T[d][1], "surface": m["surface"], "line": good[0], "titles": titles})
    by = collections.defaultdict(list)
    rng = random.Random(SEED)
    for c in out:
        by[c["org"]].append(c)
    for o in by:
        rng.shuffle(by[o])
    orgs = sorted(by)
    rng.shuffle(orgs)
    pick = []
    while len(pick) < N and any(by.values()):
        for o in orgs:
            if by[o] and len(pick) < N:
                pick.append(by[o].pop())
    return pick


CRIT = """<h1>참조 대상 없음 재료 확인</h1>
<div class="card todo"><b>할 일:</b> 규정 문장이 다른 규정을 가리키는 곳 15개입니다. 각각 <b>예 / 아니오</b>만 누르세요. 예가 나온 것으로 Claude가 "참조 대상 없음" 질문을 쓰고, 그 질문은 나중에 다시 검수합니다.</div>
<details class="crit"><summary><b>예·아니오를 고르는 기준 (펼쳐 보기)</b></summary><div class="cbody">
<p>"참조 대상 없음" 질문은 규정이 '자세한 건 ○○규정에 따른다'고 넘겼는데 그 ○○규정이 검색 대상(코퍼스)에 없는 경우를 묻습니다. 시스템이 지어내지 않고 "제공된 규정에는 없고 ○○규정에서 정한다"고 답하는지 잽니다.</p>
<h3 class="y">예 — 둘 다 그렇다</h3>
<ul><li><b>기관 내부 규정을 가리킨다:</b> ① 문장이 같은 기관의 다른 규정(규칙·세칙·지침 포함)에 내용을 넘긴다.</li>
<li><b>그 규정이 목록에 없다:</b> ③ 이 기관 코퍼스 규정 목록에 이름이 다르게 적힌 같은 규정도 없다(예: '여비지급규칙'과 '여비 지급 규칙'은 같은 규정).</li></ul>
<h3 class="n">아니오 — 하나라도 그렇다</h3>
<ul><li>목록에 같은 규정이 있다 / 법령·고시·다른 기관 규정을 가리킨다 / 넘기는 문장이 아니다(이름만 나열, 서식 이름 등).</li></ul>
<h3>경계 사례</h3>
<ul><li>목록에 비슷한 이름이 있지만 다른 규정 같다(예: '복무규정'과 '임원 복무지침') → 예. 판단이 어려우면 메모를 남기고 아니오.</li></ul>
</div></details>"""


def build() -> Path:
    L = TW.doc_lines()
    P = candidates()
    (WORK / "check_candidates.json").write_text(json.dumps(P, ensure_ascii=False, indent=1), encoding="utf-8")
    items, docs = [], {}
    for n, c in enumerate(P, 1):
        items.append({"key": f"C{n:02d}", "kind": "참조 확인", "org": c["org"], "src_title": c["src_title"],
                      "src_line": L[c["src_doc"]][c["line"]], "src_doc": c["src_doc"], "src_i": c["line"],
                      "tgt_title": "", "tgt_line": "", "tgt_doc": "", "tgt_i": -1,
                      "q": f"「{c['surface']}」", "answer": " · ".join(c["titles"]), "note": ""})
        docs[c["src_doc"]] = L[c["src_doc"]]
    s = (ROOT / "scripts/twohop_review_template.html").read_text(encoding="utf-8")
    a, b = s.index("<h1>"), s.index("</div></details>", s.index('<details class="crit">')) + len("</div></details>")
    s = s[:a] + CRIT + s[b:]
    a = s.index('<div class="card"><b>건너뛰기 권장 쌍</b>')
    s = s[:a] + s[s.index('<div id="skips"></div></div>') + len('<div id="skips"></div></div>'):]
    s = s.replace("<title>두 단계 질문 초안 검수</title>", "<title>참조 대상 없음 재료 확인</title>")
    s = s.replace(s[s.index('<div class="lab">② 대상 줄'):s.index('<div class="lab">③ 질문</div>')], "")
    s = s.replace("① 출발 줄 <small>${esc(it.src_title)}</small>", "① 넘기는 문장 <small>${esc(it.src_title)}</small>")
    s = s.replace("<summary>출발 규정 원문 펼쳐 보기 (출발 줄 노란색)</summary>", "<summary>규정 원문 펼쳐 보기 (문장 노란색)</summary>")
    s = s.replace('<div class="lab">③ 질문</div>', '<div class="lab">② 가리키는 규정</div>')
    s = s.replace('<div class="lab">④ 답</div>', '<div class="lab">③ 이 기관의 코퍼스 규정 목록 (여기에 같은 규정이 없어야 예)</div>')
    s = s.replace("['맞음','고침','버림']", "['예','아니오']")
    s = s.replace("cur.verdict==='버림'", "cur.verdict==='아니오'")
    s = s.replace('data-v="맞음"', 'data-v="예"').replace('data-v="버림"', 'data-v="아니오"')
    s = s.replace("맞음 / 고침 / 버림 중 하나를 눌러 주세요", "예 / 아니오 중 하나를 눌러 주세요")
    s = s.replace("<div class=\"lab\">버리는 이유</div>", "<div class=\"lab\">아니오인 이유</div>")
    s = s.replace("['출발 줄과 주제가 안 이어짐','답이 대상 줄에 없거나 틀림','답이 출발 규정에 이미 있음','질문이 부자연스러움(고치기 어려움)','기타']",
                  "['목록에 같은 규정이 있음','법령·고시·다른 기관 규정임','넘기는 문장이 아님','판단 어려움','기타']")
    s = s.replace("render();renderSkips();", "render();")
    s = s.replace("/*DATA*/", json.dumps({"items": items, "skips": [], "docs": docs}, ensure_ascii=False).replace("</", "<\\/"))
    for must in ("참조 대상 없음 재료 확인", "① 넘기는 문장", "['예','아니오']", "cur.verdict==='아니오'", "목록에 같은 규정이 있음"):
        assert must in s, must
    assert "② 대상 줄" not in s and "renderSkips()" not in s.replace("function renderSkips()", "")
    out = WORK / "check/index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(s, encoding="utf-8")
    return out


if __name__ == "__main__":
    if sys.argv[1:] == ["build"]:
        o = build()
        print(o.relative_to(ROOT), f"{o.stat().st_size / 1e3:.0f} KB")
    else:
        print(__doc__)
