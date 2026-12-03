"""P5 기관 선정 (plan/evidence/P5_org_selection_protocol.md 규칙 그대로).

원문 파일은 받지 않는다. 국가법령정보센터 목록(메타데이터)과 v1 청크 텍스트만 쓴다.

    python scripts/v2_org_select.py --chunks /tmp/p5/chunks_e4.jsonl --cache /tmp/p5/orglists.json \
        --out plan/evidence/P5_org_selection.json
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

KEYWORDS = ["취업", "인사", "보수", "연봉", "수당", "복무", "근무", "여비", "회계", "계약", "직제", "정원",
            "위임전결", "전결", "복리후생", "교육훈련", "퇴직", "징계", "포상"]
EXCLUDE_TITLE = ("정관", "내규 목록", "서식")
SUFFIX = re.compile(r"(규정|규칙|지침|세칙)$")
GENERIC = {"이", "본", "관계", "관련", "별도", "다른", "해당", "상기", "이하", "위", "각", "동", "그", "같은", "이사회",
           "내부", "기타", "제반", "개별", "하위", "상위", "타", "이사회운영"}
QUOTED = re.compile(r"[「『\"“]([^」』\"”\n]{2,40}?(?:규정|규칙|지침|세칙))[」』\"”]")
# 괄호 없는 이름: 띄어쓰기 없는 한 낱말(예: 인사규정, 보수규정 시행세칙). 앞말까지 잡아먹는 것을 막는다.
BARE = re.compile(r"(?:^|(?<=[\s「(,·]))([가-힣]{2,15}(?:규정|규칙|지침|세칙)(?:\s시행(?:규칙|세칙|지침))?)"
                  r"(?=\s*(?:에|을|를|이|의|으로|에서|과|와|및|제\s?\d|\(|$))", re.M)
BAD_STEM = re.compile(r"(의|에|는|은|한|른|된|할|을|를|이|가|등|제|관련|관계|시행|개정|종전|해당|다른|제반|각|본|동|위|이하|상기|호|항|조)$")
EXTERNAL = ("법", "령", "대통령", "부령", "정부", "국가", "공공기관", "고시", "조례", "공무원",
            "기획재정부", "재정경제부", "국토교통부", "고용노동부", "보건복지부", "행정안전부", "산업통상자원부",
            "과학기술정보통신부", "문화체육관광부", "농림축산식품부", "해양수산부", "환경부", "교육부", "국방부",
            "중소벤처기업부", "여성가족부", "외교부", "법무부", "통일부")
# 두 글자 앞말은 흔한 내부 규정 이름만 인정한다(관리규정·운영규정처럼 무엇인지 모르는 것은 뺀다)
SHORT_OK = {"인사", "보수", "복무", "여비", "회계", "직제", "징계", "취업", "계약", "감사", "보안", "문서", "자산", "제안",
            "연봉", "수당", "포상", "정원", "기록", "예산", "물품", "복지", "급여", "퇴직", "교육", "연수", "출장"}


def norm(title: str, org: str = "") -> str:
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", title)
    t = re.sub(r"[\s·ㆍ・「」『』\"“”]", "", t)
    if org:
        t = t.replace(re.sub(r"\s", "", org), "")
    t = re.sub(r"^(임직원|직원)", "", t)
    return SUFFIX.sub("규정", t)


def is_target(title: str) -> bool:
    return any(k in title for k in KEYWORDS) and not any(x in title for x in EXCLUDE_TITLE)


def extract_refs(text: str, own_title: str, org: str) -> set[str]:
    """'다른 내부 규정 이름 참조'를 규칙으로 뽑는다(정밀도는 P5에서 사람 표본으로 따로 잰다)."""
    out = set()
    own = norm(own_title, org)
    for m in list(QUOTED.finditer(text)) + list(BARE.finditer(text)):
        name = m.group(1).strip()
        first = re.split(r"[ ·]", name)[0]
        if first in GENERIC or name in ("규정", "규칙", "지침", "세칙"):
            continue
        stem = re.sub(r"(규정|규칙|지침|세칙)(\s시행(규칙|세칙|지침))?$", "", name.split()[0] if " " in name else name)
        if BAD_STEM.search(stem) or len(stem) < 2 or (len(stem) == 2 and stem not in SHORT_OK):
            continue
        n = norm(name, org)
        if len(n) < 4 or n == own or any(x in n[:-2] for x in EXTERNAL):
            continue
        if re.match(r"^(이|본|위|동|각|그|해당|관련|관계|별도)", n):
            continue
        out.add(n)
    return out


def org_list(org: str, cache: dict) -> list[dict]:
    if org in cache:
        return cache[org]
    import collect_lawgo as C
    rows, pg = [], 1
    while True:
        got = C.search(org, pg=pg, outmax=50)
        rows += [r for r in got if r["org"].replace(" ", "") == org.replace(" ", "")]
        if len(got) < 50 or pg >= 6:
            break
        pg += 1
    cache[org] = [{"seq": r["seq"], "title": r["title"]} for r in rows]
    return cache[org]


def fmt_count(seqs: list[str], att_cache: dict) -> int:
    import collect_lawgo as C
    exts = set()
    for s in seqs:
        if s not in att_cache:
            att_cache[s] = [a["ext"] for a in C.attachments(s)]
        exts |= {e for e in att_cache[s] if e in ("hwp", "hwpx", "pdf")}
    return len(exts)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--chunks", required=True)
    ap.add_argument("--manifest", default=str(ROOT / "data/manifests/lawgo.csv"))
    ap.add_argument("--cache", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--n", type=int, default=25)
    a = ap.parse_args(argv)

    man = [r for r in csv.DictReader(open(a.manifest, encoding="utf-8")) if not r.get("exclude")]
    docs = {r["doc_id"]: r for r in man}
    text = defaultdict(list)
    for line in open(a.chunks, encoding="utf-8"):
        c = json.loads(line)
        if c["doc_id"] in docs:
            text[c["doc_id"]].append((c["ord"], re.sub(r"^\[[^\]]*\]\n", "", c["text"])))
    refs = defaultdict(set)
    for d, parts in text.items():
        r = docs[d]
        refs[r["org"]] |= extract_refs("\n".join(t for _, t in sorted(parts)), r["title"], r["org"])

    cpath = Path(a.cache)
    cache = json.loads(cpath.read_text(encoding="utf-8")) if cpath.exists() else {"lists": {}, "att": {}}
    orgs = sorted({r["org"] for r in man})
    rows = []
    for i, org in enumerate(orgs, 1):
        lst = org_list(org, cache["lists"])
        cpath.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        pub = {}
        for x in lst:
            pub.setdefault(norm(x["title"], org), x)
        target = {k: v for k, v in pub.items() if is_target(v["title"])}
        hit = sorted(n for n in refs[org] if n in pub)
        rows.append({"org": org, "n_pub": len(target), "n_all": len(pub), "refs": len(refs[org]),
                     "refs_public": len(hit), "R": round(len(hit) / len(refs[org]), 4) if refs[org] else None,
                     "ref_names": sorted(refs[org]), "ref_hits": hit,
                     "eligible": len(target) >= 8 and len(refs[org]) >= 1})
        print(f"[{i}/{len(orgs)}] {org}: 공개 {len(pub)} 대상 {len(target)} 참조 {len(refs[org])} 공개참조 {len(hit)}",
              file=sys.stderr)

    elig = [r for r in rows if r["eligible"]]
    elig.sort(key=lambda r: (-r["R"], -r["n_pub"], r["org"]))
    # fmt는 R·N_pub 동률일 때만 순위에 영향을 준다: 동률 묶음에서만 잰다(결과는 전부 잰 것과 같다)
    groups = defaultdict(list)
    for r in elig:
        groups[(r["R"], r["n_pub"])].append(r)
    for key, g in groups.items():
        if len(g) > 1:
            for r in g:
                lst = cache["lists"][r["org"]]
                r["fmt"] = fmt_count([x["seq"] for x in lst if is_target(x["title"])], cache["att"])
                cpath.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    elig.sort(key=lambda r: (-r["R"], -r["n_pub"], -r.get("fmt", 0), r["org"]))
    chosen = elig[:a.n]

    # 규칙 1절: 1차 자격 기관이 n개보다 적으면 2차 모집단(v1과 같은 검색어로 나온, v1에 없던 기관)으로 채운다.
    # R는 미측정, N_pub 내림차순(동률이면 fmt, 기관명).
    second = []
    if len(chosen) < a.n:
        import collect_lawgo as C
        found = cache.setdefault("queries", {})
        for q in C.DEFAULT_QUERIES:
            if q not in found:
                rows_q, pg = [], 1
                while True:
                    got = C.search(q, pg=pg, outmax=50)
                    rows_q += [g["org"] for g in got]
                    if len(got) < 50 or pg >= 6:
                        break
                    pg += 1
                found[q] = rows_q
                cpath.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        cand = sorted({o for v in found.values() for o in v if o} - set(orgs))
        for i, org in enumerate(cand, 1):
            lst = org_list(org, cache["lists"])
            cpath.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
            pub = {}
            for x in lst:
                pub.setdefault(norm(x["title"], org), x)
            n_pub = sum(1 for v in pub.values() if is_target(v["title"]))
            second.append({"org": org, "n_pub": n_pub, "n_all": len(pub), "refs": None, "refs_public": None,
                           "R": None, "ref_names": [], "ref_hits": [], "eligible": n_pub >= 8, "population": 2})
            print(f"[2차 {i}/{len(cand)}] {org}: 대상 {n_pub}", file=sys.stderr)
        el2 = [r for r in second if r["eligible"]]
        groups2 = defaultdict(list)
        for r in el2:
            groups2[r["n_pub"]].append(r)
        need = a.n - len(chosen)
        el2.sort(key=lambda r: (-r["n_pub"], r["org"]))
        cut = el2[need - 1]["n_pub"] if len(el2) >= need else None
        for r in el2:   # fmt는 선정 경계의 동률 묶음에서만 잰다
            if cut is not None and r["n_pub"] == cut and len(groups2[cut]) > 1:
                lst = cache["lists"][r["org"]]
                r["fmt"] = fmt_count([x["seq"] for x in lst if is_target(x["title"])], cache["att"])
                cpath.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        el2.sort(key=lambda r: (-r["n_pub"], -r.get("fmt", 0), r["org"]))
        chosen = chosen + el2[:need]

    picks = {}
    for r in chosen:
        org, lst = r["org"], cache["lists"][r["org"]]
        pub = {}
        for x in lst:
            pub.setdefault(norm(x["title"], org), x)
        sel, seen = [], set()

        def add(x, why):
            if x and x["seq"] not in seen and len(sel) < 10:
                seen.add(x["seq"])
                sel.append({**x, "why": why})
        for n in r["ref_hits"]:
            add(pub[n], "v1 참조 대상")
        for d in man:
            if d["org"] == org:
                add(pub.get(norm(d["title"], org)), "v1 재사용")
        for k in KEYWORDS:
            for n, x in sorted(pub.items()):
                if k in x["title"] and is_target(x["title"]):
                    add(x, f"대상 분류({k})")
        picks[org] = sel

    res = {"protocol": "plan/evidence/P5_org_selection_protocol.md", "population": len(orgs),
           "eligible": len(elig), "selected": [r["org"] for r in chosen],
           "second_population_needed": len(elig) < a.n, "second_population": len(second),
           "second_eligible": sum(1 for r in second if r["eligible"]),
           "rows": rows + second, "picks": picks,
           "n_picks": sum(len(v) for v in picks.values())}
    Path(a.out).write_text(json.dumps(res, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"자격 {len(elig)}/{len(orgs)}, 선정 {len(chosen)}, 규정 {res['n_picks']}건", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
