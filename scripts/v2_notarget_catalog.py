"""자연 결측(참조 대상 없음 참고 묶음) 후보의 대상 규정이 국가법령정보센터 공개 목록에 있는지 다시 확인.

파일은 받지 않고 목록(메타데이터)만 조회한다. 후보마다 두 가지로 찾는다.
1) 기관 이름으로 목록 전체(페이지 끝까지)  2) 대상 규정 이름(끝말 뺀 핵심어)으로 검색 후 같은 기관만.
이름 비교는 띄어쓰기·괄호·끝말(규정·규칙·세칙·지침·요령·기준) 무시. 목록에 있으면 첨부 파일 종류도 본다.

입력: data/v2/work/notarget/drafts.json  출력: data/v2/work/notarget/catalog_check.json (모두 gitignore)
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import collect_lawgo as C  # noqa: E402

WORK = ROOT / "data" / "v2" / "work" / "notarget"
SUF = re.compile(r"(시행)?(규정|규칙|세칙|지침|요령|기준)$")


def core(s: str) -> str:
    return SUF.sub("", re.sub(r"[\s「」『』()（）㈜]|\(주\)", "", s))


def same_org(a: str, b: str) -> bool:
    n = lambda s: re.sub(r"[\s㈜]|\(주\)|주식회사", "", s)  # noqa: E731
    return n(a) == n(b)


def org_catalog(org: str, cache: dict) -> list[dict]:
    if org not in cache:
        rows, pg = [], 1
        while True:
            got = C.search(org, pg=pg, outmax=50)
            rows += [r for r in got if same_org(r["org"], org)]
            if len(got) < 50 or pg >= 30:
                break
            pg += 1
            time.sleep(0.5)
        cache[org] = [{"seq": r["seq"], "title": r["title"]} for r in rows]
    return cache[org]


def main() -> None:
    drafts = json.loads((WORK / "drafts.json").read_text(encoding="utf-8"))
    cache: dict = {}
    out = []
    for d in drafts:
        tgt, org = d["target"], d["org"]
        cat = org_catalog(org, cache)
        hit = [r for r in cat if core(r["title"]) == core(tgt)]
        near = [r for r in cat if r not in hit and core(tgt) and (core(tgt) in core(r["title"]) or core(r["title"]) in core(tgt))]
        q = core(tgt) or tgt
        by_name = [r for r in C.search(q, outmax=50) if same_org(r["org"], org)]
        hit += [{"seq": r["seq"], "title": r["title"]} for r in by_name
                if core(r["title"]) == core(tgt) and r["seq"] not in {h["seq"] for h in hit}]
        for h in hit:
            h["files"] = [a["ext"] for a in C.attachments(h["seq"])]
            time.sleep(0.3)
        out.append({"key": d["key"], "org": org, "target": tgt, "catalog_size": len(cat),
                    "in_catalog": hit, "similar": [r["title"] for r in near][:5]})
        time.sleep(0.5)
    (WORK / "catalog_check.json").write_text(json.dumps({"date": time.strftime("%Y-%m-%d %H:%M"), "items": out,
                                                         "catalog_sizes": {k: len(v) for k, v in cache.items()}},
                                                        ensure_ascii=False, indent=1), encoding="utf-8")
    for x in out:
        print(x["key"], x["org"], x["target"], "→", "목록에 있음" if x["in_catalog"] else "목록에 없음",
              [(h["title"], h["files"]) for h in x["in_catalog"]], "비슷:", x["similar"])


if __name__ == "__main__":
    main()
