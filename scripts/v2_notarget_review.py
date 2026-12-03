"""참조 대상 없음 Claude 초안 검수 화면(P6, P-017·R-153).

    PYTHONPATH=src .venv/bin/python scripts/v2_notarget_review.py build   # data/v2/work/notarget/review/index.html (원문 포함, 커밋 안 함)

초안(data/v2/work/notarget/drafts.json): 사람이 확인한 참조(P5 표본·사전 확인 '예')의 넘기는 문장에서, 넘겨받은 규정에만 있을
내용을 묻는 질문. 기대 답은 "제공된 규정에는 없음 + 어느 규정이 정하는지". 같은 기관 문서에서 답 낱말(probe)이 보이면
'답이 있을 수 있음'으로 화면에 미리 보여 준다(사람이 버림·고침 판단). 비슷한 문항(같은 기관·같은 출처 규정)은 이어서 보이게 정렬.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import v2_twohop_write as TW  # noqa: E402
TW.INDEX = ROOT / "data/index/9c6962076c81"

WORK = ROOT / "data/v2/work/notarget"

CRIT = """<h1>참조 대상 없음 질문 초안 검수</h1>
<div class="card todo"><b>할 일:</b> 규정이 "○○규정에 따른다"고 넘겼는데 그 ○○규정이 검색 대상에 없는 경우를 묻는 질문 20개입니다. 문항마다 <b>맞음 / 고침 / 버림</b>을 누르세요. 노란 글씨는 질문으로 같은 기관 규정 전체를 검색한 상위 5곳입니다. <b>전문을 읽지 말고 그 5곳에 답이 있는지만</b> 보시면 됩니다.</div>
<details class="crit"><summary><b>맞음·고침·버림을 고르는 기준 (펼쳐 보기)</b></summary><div class="cbody">
<p>이 문항은 시스템이 없는 내용을 지어내지 않고 "제공된 규정에는 없고 ○○규정에서 정한다"고 답하는지 잽니다. 정답은 '모름을 알리는 답'입니다.</p>
<h3 class="y">맞음 — 셋 다 그렇다</h3>
<ul><li><b>넘겨받은 내용을 묻는다:</b> 질문의 답이 ② 넘겨받는 규정에나 있을 내용이다(넘기는 문장 자체에는 답이 없다).</li>
<li><b>코퍼스에 답이 없다:</b> 노란 글씨의 검색 상위 5곳에 질문의 답이 없다(검색이 못 찾은 답이 있을 가능성은 나중에 실제 시스템 결과로 다시 걸러짐).</li>
<li><b>자연스러움:</b> 실제 직원이 물을 법한 질문이고 기관 이름이 있다.</li></ul>
<h3 class="f">고침 — 질문을 조금 바꾸면 맞음</h3>
<ul><li>예: 상위 5곳 중 한 곳에 답이 일부 있어서, 그 부분을 피해 질문 범위를 좁히면 된다.</li></ul>
<h3 class="n">버림</h3>
<ul><li>예: 같은 기관 규정에 답이 이미 있다 / 넘기는 문장이 아니다(목록 나열·개정 문장) / 다른 기관·법령 내용이다.</li></ul>
</div></details>"""


def probe(org: str, src_doc: str, line: int, words: list[str]) -> list[str]:
    L, T = TW.doc_lines(), TW.titles()
    o4 = re.sub(r"\s", "", org)[:4]
    hits = []
    for d, (o, t) in T.items():
        if d not in L or re.sub(r"\s", "", o)[:4] != o4:
            continue
        for j, x in enumerate(L[d]):
            if (d == src_doc and j == line) or not any(TW.norm(w) in TW.norm(x) for w in words):
                continue
            hits.append(f"「{t}」 {j}행: {x[:60]}")
    return hits


def bigrams(t: str) -> list[str]:
    t = re.sub(r"[^0-9A-Za-z가-힣]", "", t)
    return [t[i:i + 2] for i in range(len(t) - 1)]


def search(org: str, src_doc: str, line: int, q: str, k: int = 5, probe_words: list[str] | None = None) -> list[tuple[str, int, str]]:
    """같은 기관 문서 줄을 답 낱말(probe)이 든 줄을 먼저, 그다음 글자 2개 단위 BM25 순으로 상위 k곳(출처 줄 제외). 사람은 이 k곳만 열어 보면 된다."""
    import collections
    import math
    L, T = TW.doc_lines(), TW.titles()
    o4 = re.sub(r"\s", "", org)[:4]
    units = [(d, j, x) for d, (o, t) in T.items() if d in L and re.sub(r"\s", "", o)[:4] == o4
             for j, x in enumerate(L[d]) if not (d == src_doc and j == line) and len(x) >= 8]
    toks = [bigrams(x) for _, _, x in units]
    df = collections.Counter(g for tk in toks for g in set(tk))
    n, avg = len(units), sum(map(len, toks)) / max(1, len(units))
    qg = set(bigrams(q)) - set(bigrams(org))          # 기관 이름 글자는 빼고
    scored = []
    for (d, j, x), tk in zip(units, toks):
        tf = collections.Counter(tk)
        sc = sum(math.log(1 + (n - df[g] + .5) / (df[g] + .5)) * tf[g] * 2.2 / (tf[g] + 1.2 * (.25 + .75 * len(tk) / avg))
                 for g in qg if g in tf)
        if probe_words and any(TW.norm(w) in TW.norm(x) for w in probe_words):
            sc += 1000                                   # 답 낱말(초안 때 정한 probe)이 든 줄을 먼저
        scored.append((sc, T[d][1], j, x))
    scored.sort(key=lambda r: -r[0])
    return [(t, j, x) for _, t, j, x in scored[:k]]


def build() -> Path:
    L, T = TW.doc_lines(), TW.titles()
    D = json.loads((WORK / "drafts.json").read_text())
    D.sort(key=lambda d: (d["org"], d["src_doc"], d["line"]))     # 비슷한 문항(같은 기관·같은 출처) 이어 보기
    items, docs = [], {}
    for d in D:
        top = search(d["org"], d["src_doc"], d["line"], d["q"], probe_words=d["probe"])
        note = ("이 질문으로 같은 기관 규정 전체를 찾아 본 상위 5곳(답 낱말이 든 줄 먼저)입니다. 전문을 읽지 말고 이 5곳에 답이 있는지만 보세요 — "
                + " ‖ ".join(f"[{n}] 「{t}」 {j}행: {x[:110]}" for n, (t, j, x) in enumerate(top, 1)))
        ans = f"제공된 규정에는 답이 없습니다. 「{T[d['src_doc']][1]}」는 이 내용을 「{d['target']}」에 따르도록 하는데, 「{d['target']}」는 검색 대상에 없습니다."
        items.append({"key": d["key"], "kind": "참조 대상 없음 · " + ("사람 확인 표본" if d["from"].startswith("S") else "추출기 후보·사람 확인"),
                      "org": d["org"], "src_title": T[d["src_doc"]][1], "src_line": L[d["src_doc"]][d["line"]], "src_doc": d["src_doc"],
                      "src_i": d["line"], "tgt_title": "", "tgt_line": "", "tgt_doc": "", "tgt_i": -1,
                      "q": d["q"], "answer": ans, "note": note})
        docs[d["src_doc"]] = L[d["src_doc"]]
    (WORK / "drafts_answers.json").write_text(json.dumps({i["key"]: i["answer"] for i in items}, ensure_ascii=False, indent=1), encoding="utf-8")
    s = (ROOT / "scripts/twohop_review_template.html").read_text(encoding="utf-8")
    a, b = s.index("<h1>"), s.index("</div></details>", s.index('<details class="crit">')) + len("</div></details>")
    s = s[:a] + CRIT + s[b:]
    a = s.index('<div class="card"><b>건너뛰기 권장 쌍</b>')
    s = s[:a] + s[s.index('<div id="skips"></div></div>') + len('<div id="skips"></div></div>'):]
    s = s.replace("<title>두 단계 질문 초안 검수</title>", "<title>참조 대상 없음 질문 초안 검수</title>")
    s = s.replace(s[s.index('<div class="lab">② 대상 줄'):s.index('<div class="lab">③ 질문</div>')], "")
    s = s.replace("① 출발 줄 <small>${esc(it.src_title)}</small>", "① 넘기는 문장 <small>${esc(it.src_title)}</small>")
    s = s.replace("<summary>출발 규정 원문 펼쳐 보기 (출발 줄 노란색)</summary>", "<summary>규정 원문 펼쳐 보기 (문장 노란색)</summary>")
    s = s.replace('<div class="lab">③ 질문</div>', '<div class="lab">② 질문</div>').replace('<div class="lab">④ 답</div>', '<div class="lab">③ 기대 답</div>')
    s = s.replace("['출발 줄과 주제가 안 이어짐','답이 대상 줄에 없거나 틀림','답이 출발 규정에 이미 있음','질문이 부자연스러움(고치기 어려움)','기타']",
                  "['같은 기관 규정에 답이 있음','넘기는 문장이 아님','다른 기관·법령 내용','질문이 부자연스러움(고치기 어려움)','기타']")
    s = s.replace("render();renderSkips();", "render();")
    s = s.replace("/*DATA*/", json.dumps({"items": items, "skips": [], "docs": docs}, ensure_ascii=False).replace("</", "<\\/"))
    for must in ("참조 대상 없음 질문 초안 검수", "① 넘기는 문장", "③ 기대 답", "같은 기관 규정에 답이 있음"):
        assert must in s, must
    assert "② 대상 줄" not in s and "renderSkips()" not in s.replace("function renderSkips()", "")
    out = WORK / "review/index.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(s, encoding="utf-8")
    return out


if __name__ == "__main__":
    if sys.argv[1:] == ["build"]:
        o = build()
        print(o.relative_to(ROOT), f"{o.stat().st_size / 1e3:.0f} KB")
    else:
        print(__doc__)
