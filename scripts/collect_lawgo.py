"""P0 수집 스파이크: 국가법령정보센터 '공공기관 정관·규정' 원문 첨부 수집.

두 단계로 나눈다.
  discover  메타데이터만 조회한다(목록·첨부 목록 HTML). 파일은 받지 않는다.
            → data/raw/lawgo/candidates.jsonl
  download  사람이 승인한 범위만 받는다. → data/raw/lawgo/files/ + data/manifests/lawgo.csv

이용 근거(2026-11-26 확인, plan/evidence/README·이용 조건 메모 참고):
국가법령정보센터 '법적효력/저작권' 안내 — 제공 법령정보는 공공데이터법에 따라 개방되며
영리 목적을 포함해 자유롭게 활용할 수 있다(제3자 권리 포함 정보는 제공 대상에서 제외).
robots.txt는 전체 허용. 서버 부담을 줄이려고 요청 사이에 간격을 둔다.

표준 라이브러리만 쓴다.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://www.law.go.kr/LSW/"
UA = "rag-eval-portfolio/0.1 (research; contact via github woon-kil)"
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "raw" / "lawgo"
DELAY = 1.5  # 요청 간격(초)

DEFAULT_QUERIES = ["보수규정", "여비규정", "복리후생", "인사규정", "회계규정", "계약사무",
                   "위임전결", "직제규정", "수당", "취업규칙", "안전보건", "정보보안"]


def _req(url: str, data: dict | None = None) -> bytes:
    body = urllib.parse.urlencode(data).encode() if data else None
    req = urllib.request.Request(url, data=body, headers={"User-Agent": UA})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                out = r.read()
            time.sleep(DELAY)
            return out
        except OSError as exc:  # URLError·timeout: 간격을 늘려 다시 시도
            print(f"재시도 {attempt + 1}/3: {exc}", file=sys.stderr)
            time.sleep(DELAY * 4 * (attempt + 1))
    raise RuntimeError(f"요청 실패: {url}")


SECTIONS = {"pub": (63, 285), "local": (467, 509)}  # 공공기관 정관·규정, 지방공사·공단 등 규정


def split_org(title: str) -> tuple[str, str]:
    """'(코레일로지스(주)) 임원보수 규정' → ('코레일로지스(주)', '임원보수 규정'). 괄호 중첩을 센다."""
    if not title.startswith("("):
        return "", title
    depth = 0
    for i, ch in enumerate(title):
        depth += {"(": 1, ")": -1}.get(ch, 0)
        if depth == 0:
            return title[1:i], title[i + 1:].strip()
    return "", title


RULE_WORDS = ("규정", "규칙", "세칙", "지침", "강령", "기준", "요령", "내규", "정관")


def org_title(raw: str) -> tuple[str, str]:
    """목록 제목 원문 → (기관, 규정명). '(기관) 규정명'은 괄호 균형으로 나누고, 괄호 없이
    '대한적십자사 계약사무 시행규칙'처럼 기관명으로 시작하면 첫 낱말(‘주식회사 X’는 두 낱말)을 기관으로 본다.
    첫 낱말이 이미 규정명(…규정·…규칙 등)이면 기관을 비운다(I-047)."""
    org, rest = split_org(raw)
    if org:
        return org, rest
    words = raw.split()
    if len(words) < 2:
        return "", raw
    n = 2 if words[0] in ("주식회사", "재단법인", "사단법인") and len(words) > 2 else 1
    head = " ".join(words[:n])
    if any(head.endswith(w) for w in RULE_WORDS):
        return "", raw
    return head, " ".join(words[n:])


def org_from_meta(meta: str) -> str:
    """'[제1390호, 법무부예규, 2026. 10. 1.]' 안쪽에서 발령 기관을 찾는다. 번호가 없는 경우도 있다."""
    for part in (x.strip() for x in meta.split(",")):
        m = re.match(r"(.+?)(고시|훈령|예규|공고|지침|규정|지시|내규|세칙)$", part)
        if m and not re.match(r"제?\d", part):
            return m.group(1)
    return ""


def search(query: str, pg: int = 1, outmax: int = 50, section: str = "pub") -> list[dict]:
    """목록 페이지에서 (기관, 규정명, schlPubRulSeq)를 뽑는다."""
    sub, tab = SECTIONS[section]
    params = {"menuId": 13, "subMenuId": sub, "tabMenuId": tab, "tabMenuIdx": 1, "section": "schlPubRulNm",
              "outmax": outmax, "pg": pg, "selSort": "10asc", "query": query, "nwYn": "Y"}
    t = _req(BASE + "schlPubRulSc.do?" + urllib.parse.urlencode(params)).decode("utf-8", "replace")
    rows = []
    for m in re.finditer(r"showDefSchlPubRul\('(\d+)'[^>]*>(.*?)</a>", t, re.S):
        title = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", m.group(2)))).strip()
        org, rest = org_title(title)
        rows.append({"seq": m.group(1), "org": org, "title": rest, "query": query, "section": section})
    return rows


def attachments(seq: str) -> list[dict]:
    t = _req(BASE + "schlPubRulAttFlList.do", {"schlPubRulSeq": seq}).decode("utf-8", "replace")
    out = []
    for m in re.finditer(r'href="(flDownload\.do\?flSeq=(\d+))"[^>]*>(.*?)</a>', t, re.S):
        name = html.unescape(re.sub(r"<[^>]+>", "", m.group(3))).strip()
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        out.append({"flSeq": m.group(2), "name": name, "ext": ext, "url": BASE + m.group(1)})
    return out


def discover(queries: list[str], per_query: int, out: Path, section: str = "pub") -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    seen = set()
    if out.exists():
        seen = {json.loads(l)["seq"] for l in out.read_text(encoding="utf-8").splitlines() if l.strip()}
    with out.open("a", encoding="utf-8") as f:
        for q in queries:
            rows = [r for r in search(q, section=section) if r["seq"] not in seen][:per_query]
            for r in rows:
                r["attachments"] = attachments(r["seq"])
                r["page_url"] = BASE + f"schlPubRulInfoP.do?schlPubRulSeq={r['seq']}"
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
                f.flush()
                seen.add(r["seq"])
            print(f"{q}: {len(rows)}건", file=sys.stderr)


BYL_QUERIES = ["지급기준", "기준표", "산정기준", "보수표", "수수료", "평가기준", "배점", "단가"]


def search_byl(query: str, outmax: int = 50) -> list[dict]:
    """행정규칙 별표 검색. 별표마다 HWP·PDF 두 파일이 있다. 같은 내용이므로 PDF만 후보로 쓴다.
    [별지]·[서식](빈 양식)은 빼고 [별표](기준표 등 표 위주)만 남긴다."""
    params = {"menuId": 9, "subMenuId": 57, "tabMenuId": 267, "query": query, "outmax": outmax, "pg": 1}
    t = _req(BASE + "admRulBylSc.do?" + urllib.parse.urlencode(params)).decode("utf-8", "replace")
    out = []
    for tr in re.findall(r"<tr>.*?</tr>", t, re.S):
        pdf = re.search(r"btnPdf\" onclick=\"location.href='flDownload\.do\?flSeq=(\d+)", tr)
        byl = re.search(r"showDetailAdmByl\('(\d+)','(\d+)'[^>]*>(.*?)</a>", tr, re.S)
        tit = re.search(r'<td class="tit">(.*?)<br\s*/?>\s*\[(.*?)\]</td>', tr, re.S)
        if not (pdf and byl and tit):
            continue
        byl_title = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", byl.group(3)))).strip()
        if not byl_title.startswith("[별표"):
            continue
        out.append({"seq": f"byl{byl.group(1)}", "rule_seq": byl.group(2),
                    "org": org_from_meta(html.unescape(tit.group(2))),
                    "title": re.sub(r"\s+", " ", html.unescape(tit.group(1))).strip() + " " + byl_title,
                    "query": query, "section": "admrul_byl",
                    "attachments": [{"flSeq": pdf.group(1), "name": byl_title + ".pdf", "ext": "pdf",
                                     "url": BASE + f"flDownload.do?flSeq={pdf.group(1)}"}],
                    "page_url": BASE + f"admRulBylSc.do?menuId=9&subMenuId=57&tabMenuId=267&query={urllib.parse.quote(query)}"})
    return out


def discover_byl(queries: list[str], per_query: int, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    seen = set()
    if out.exists():
        seen = {json.loads(l)["seq"] for l in out.read_text(encoding="utf-8").splitlines() if l.strip()}
    with out.open("a", encoding="utf-8") as f:
        for q in queries:
            rows = [r for r in search_byl(q) if r["seq"] not in seen][:per_query]
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
                f.flush()
                seen.add(r["seq"])
            print(f"별표 {q}: {len(rows)}건", file=sys.stderr)


TABLE_HINTS = ("보수", "여비", "수당", "회계", "위임전결", "직제", "복리후생", "계약")


def select(cand: Path, n_hwp: int = 30, n_pdf: int = 20, max_per_org: int = 4) -> list[dict]:
    """승인 요청용 후보 선택. HWPX는 전부, PDF(별표)와 HWP는 표가 많을 법한 규정을 먼저,
    기관당 max_per_org건까지만 고른다. 결과는 사람에게 보여줄 목록이다."""
    rows = [json.loads(l) for l in cand.read_text(encoding="utf-8").splitlines() if l.strip()]
    per_org: dict[str, int] = {}
    picked = []

    def take(r, a):
        if per_org.get(r["org"], 0) >= max_per_org:
            return False
        per_org[r["org"]] = per_org.get(r["org"], 0) + 1
        picked.append({"flSeq": a["flSeq"], "ext": a["ext"], "org": r["org"], "title": r["title"]})
        return True

    hint = lambda r: any(h in r["title"] for h in TABLE_HINTS)
    for ext, limit in (("hwpx", 99), ("pdf", n_pdf), ("hwp", n_hwp)):
        cnt = 0
        for r in sorted(rows, key=lambda r: not hint(r)):
            for a in r["attachments"][:1]:
                if a["ext"] == ext and cnt < limit and take(r, a):
                    cnt += 1
    return picked


def select_expand(cand: Path, manifest: Path, target_total: int = 200, max_per_org: int = 4,
                  ext_order: tuple = ("hwpx", "pdf", "hwp")) -> list[dict]:
    """P2 코퍼스 확장(R-058): 이미 받은 규정(seq)은 빼고, 기관당(기존 포함) max_per_org건까지,
    목표 총 문서 수(target_total, 기존 평가 대상 포함)를 채울 만큼 고른다. 규정마다 첫 첨부 하나.
    형식은 ext_order 순으로 번갈아 뽑아 섞는다(HWPX 우선 — 희소). 결과는 사람에게 보여줄 목록."""
    rows = [json.loads(l) for l in cand.read_text(encoding="utf-8").splitlines() if l.strip()]
    have = list(csv.DictReader(manifest.open(encoding="utf-8")))
    have_seq = {r["doc_id"].split("-")[1] for r in have}
    live = [r for r in have if not r.get("exclude") and not r.get("dup_of")]
    per_org: dict[str, int] = {}
    for r in live:
        per_org[r["org"]] = per_org.get(r["org"], 0) + 1
    need = max(0, target_total - len(live))
    pools = {e: [] for e in ext_order}
    for r in sorted(rows, key=lambda r: (r["org"], r["title"], r["seq"])):
        if r["seq"] in have_seq or not r["attachments"]:
            continue
        a = r["attachments"][0]
        if a["ext"] in pools:
            pools[a["ext"]].append((r, a))
    picked, seen_seq = [], set()
    while len(picked) < need and any(pools.values()):
        for e in ext_order:
            while pools[e]:
                r, a = pools[e].pop(0)
                if r["seq"] in seen_seq or per_org.get(r["org"], 0) >= max_per_org:
                    continue
                per_org[r["org"]] = per_org.get(r["org"], 0) + 1
                seen_seq.add(r["seq"])
                picked.append({"flSeq": a["flSeq"], "ext": a["ext"], "org": r["org"], "title": r["title"], "seq": r["seq"]})
                break
            if len(picked) >= need:
                break
    return picked


def fix_orgs(cand: Path, queries: list[str]) -> dict:
    """후보의 기관·규정명을 목록 페이지 원문 제목으로 다시 나눈다(I-047). 첨부 목록은 다시 받지 않는다."""
    raw = {}
    for q in queries:
        for r in search_raw(q):
            raw[r[0]] = r[1]
    rows = [json.loads(l) for l in cand.read_text(encoding="utf-8").splitlines() if l.strip()]
    changed = 0
    for r in rows:
        if r["seq"] in raw:
            org, title = org_title(raw[r["seq"]])
            if (org, title) != (r["org"], r["title"]):
                r["org_before"], r["title_before"] = r["org"], r["title"]
                r["org"], r["title"] = org, title
                changed += 1
    cand.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return {"rules": len(rows), "raw_titles": len(raw), "changed": changed, "org_empty": sum(not r["org"] for r in rows)}


def search_raw(query: str, outmax: int = 50, section: str = "pub") -> list[tuple[str, str]]:
    sub, tab = SECTIONS[section]
    params = {"menuId": 13, "subMenuId": sub, "tabMenuId": tab, "tabMenuIdx": 1, "section": "schlPubRulNm",
              "outmax": outmax, "pg": 1, "selSort": "10asc", "query": query, "nwYn": "Y"}
    t = _req(BASE + "schlPubRulSc.do?" + urllib.parse.urlencode(params)).decode("utf-8", "replace")
    return [(m.group(1), re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", m.group(2)))).strip())
            for m in re.finditer(r"showDefSchlPubRul\('(\d+)'[^>]*>(.*?)</a>", t, re.S)]


def summarize(path: Path) -> dict:
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    ext: dict[str, int] = {}
    for r in rows:
        for a in r["attachments"]:
            ext[a["ext"]] = ext.get(a["ext"], 0) + 1
    return {"rules": len(rows), "orgs": len({r["org"] for r in rows}),
            "with_attachment": sum(1 for r in rows if r["attachments"]), "attachment_ext": ext}


def download(candidates: Path, selection: Path, files_dir: Path, manifest: Path) -> None:
    """selection: 받을 flSeq 목록(한 줄에 하나). 사람이 승인한 범위만 담는다."""
    want = {l.strip() for l in selection.read_text(encoding="utf-8").splitlines() if l.strip()}
    rows = [json.loads(l) for l in candidates.read_text(encoding="utf-8").splitlines() if l.strip()]
    files_dir.mkdir(parents=True, exist_ok=True)
    new_manifest = not manifest.exists()
    old_rows = [] if new_manifest else list(csv.DictReader(manifest.open(encoding="utf-8")))
    have = {r["doc_id"] for r in old_rows}
    sha_have = {r["sha256"]: r["doc_id"] for r in old_rows if not r.get("dup_of")}
    with manifest.open("a", newline="", encoding="utf-8") as mf:
        w = csv.writer(mf, lineterminator="\r\n")
        if new_manifest:
            w.writerow(["doc_id", "org", "title", "file_name", "ext", "bytes", "sha256", "source_url",
                        "page_url", "license_basis", "retrieved_at", "dup_of", "exclude"])
        for r in rows:
            for a in r["attachments"]:
                if a["flSeq"] not in want:
                    continue
                doc_id = f"lawgo-{r['seq']}-{a['flSeq']}"
                if doc_id in have:      # 재실행해도 중복 행·중복 요청을 만들지 않는다
                    continue
                data = _req(a["url"])
                sha = hashlib.sha256(data).hexdigest()
                (files_dir / f"{doc_id}.{a['ext']}").write_bytes(data)
                dup = sha_have.get(sha, "")          # 바이트가 같은 파일은 dup_of로 표시(색인 제외)
                w.writerow([doc_id, r["org"], r["title"], a["name"], a["ext"], len(data), sha, a["url"],
                            r["page_url"], "국가법령정보센터 법적효력/저작권 안내(공공데이터법 개방)",
                            time.strftime("%Y-%m-%dT%H:%M:%S%z"), dup, ""])
                sha_have.setdefault(sha, doc_id)
                print(f"{doc_id} {a['ext']} {len(data)}B", file=sys.stderr)


def fetch_manifest(manifest: Path | list[Path], files_dir: Path, fetch=None, only: set[str] | None = None) -> dict:
    """재현용(P4): 커밋된 manifest(lawgo.csv)의 원문을 다시 받고 sha256을 대조한다.
    이미 있고 해시가 같은 파일은 받지 않는다. 해시가 다르면 파일을 남기지 않고 불일치로 보고한다
    (기관이 원문을 바꾼 경우: 결과 수치가 달라질 수 있으므로 조용히 넘어가지 않는다)."""
    fetch = fetch or _req
    files_dir.mkdir(parents=True, exist_ok=True)
    rows, seen = [], set()
    for m in (manifest if isinstance(manifest, list) else [manifest]):     # v2: 여러 매니페스트, 앞에 나온 행 우선
        for r in csv.DictReader(m.open(encoding="utf-8")):
            if r["doc_id"] not in seen and (only is None or r["doc_id"] in only):
                seen.add(r["doc_id"])
                rows.append(r)
    if only is not None and seen != only:
        raise SystemExit(f"매니페스트에 없는 문서 {len(only - seen)}개: {sorted(only - seen)[:3]}")
    out = {"total": len(rows), "have": 0, "fetched": 0, "mismatch": []}
    for r in rows:
        dest = files_dir / f"{r['doc_id']}.{r['ext']}"
        if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == r["sha256"]:
            out["have"] += 1
            continue
        data = fetch(r["source_url"])
        if hashlib.sha256(data).hexdigest() != r["sha256"]:
            out["mismatch"].append(r["doc_id"])
            print(f"해시 불일치: {r['doc_id']}", file=sys.stderr)
            continue
        dest.write_bytes(data)
        out["fetched"] += 1
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("discover")
    d.add_argument("--queries", nargs="*", default=DEFAULT_QUERIES)
    d.add_argument("--per-query", type=int, default=10)
    d.add_argument("--section", choices=["pub", "local"], default="pub")
    db = sub.add_parser("discover-byl")
    db.add_argument("--queries", nargs="*", default=BYL_QUERIES)
    db.add_argument("--per-query", type=int, default=5)
    sub.add_parser("summary")
    sel = sub.add_parser("select")
    sel.add_argument("--out", default=str(OUT / "selection.txt"))
    fo = sub.add_parser("fix-orgs")
    fo.add_argument("--queries", nargs="*", default=DEFAULT_QUERIES)
    se = sub.add_parser("select-expand")
    se.add_argument("--target-total", type=int, default=200)
    se.add_argument("--max-per-org", type=int, default=4)
    se.add_argument("--out", default=str(OUT / "selection_p2.txt"))
    dl = sub.add_parser("download")
    dl.add_argument("--selection", required=True)
    fm = sub.add_parser("fetch-manifest", help="재현용: data/manifests/lawgo.csv의 원문을 받고 sha256 대조")
    fm.add_argument("--corpus", help="v2: 코퍼스 목록(예: data/manifests/corpus_v2f.txt)의 문서만, 매니페스트 lawgo*.csv 전체에서 찾음")
    args = ap.parse_args(argv)
    if args.cmd == "fetch-manifest":
        if args.corpus:
            only = {ln.strip() for ln in (ROOT / args.corpus).read_text(encoding="utf-8").splitlines()
                    if ln.strip() and not ln.startswith("#")}
            mans = [ROOT / "data" / "manifests" / n for n in ("lawgo.csv", "lawgo_v2.csv", "lawgo_v2b.csv")]
            res = fetch_manifest(mans, OUT / "files", only=only)
        else:
            res = fetch_manifest(ROOT / "data" / "manifests" / "lawgo.csv", OUT / "files")
        print(json.dumps(res, ensure_ascii=False))
        return 1 if res["mismatch"] else 0
    cand = OUT / "candidates.jsonl"
    if args.cmd == "discover":
        discover(args.queries, args.per_query, cand, args.section)
    if args.cmd == "discover-byl":
        discover_byl(args.queries, args.per_query, cand)
    if args.cmd in ("discover", "discover-byl", "summary"):
        print(json.dumps(summarize(cand), ensure_ascii=False, indent=1))
    if args.cmd == "select":
        picked = select(cand)
        Path(args.out).write_text("\n".join(p["flSeq"] for p in picked) + "\n", encoding="utf-8")
        (Path(args.out).with_suffix(".jsonl")).write_text(
            "".join(json.dumps(p, ensure_ascii=False) + "\n" for p in picked), encoding="utf-8")
        from collections import Counter
        print(json.dumps({"files": len(picked), "ext": Counter(p["ext"] for p in picked),
                          "orgs": len({p["org"] for p in picked})}, ensure_ascii=False))
    if args.cmd == "fix-orgs":
        print(json.dumps(fix_orgs(cand, args.queries), ensure_ascii=False))
    if args.cmd == "select-expand":
        picked = select_expand(cand, ROOT / "data" / "manifests" / "lawgo.csv", args.target_total, args.max_per_org)
        Path(args.out).write_text("\n".join(p["flSeq"] for p in picked) + "\n", encoding="utf-8")
        Path(args.out).with_suffix(".jsonl").write_text("".join(json.dumps(p, ensure_ascii=False) + "\n" for p in picked), encoding="utf-8")
        from collections import Counter
        print(json.dumps({"new_files": len(picked), "ext": Counter(p["ext"] for p in picked),
                          "orgs": len({p["org"] for p in picked})}, ensure_ascii=False))
    if args.cmd == "download":
        download(cand, Path(args.selection), OUT / "files", ROOT / "data" / "manifests" / "lawgo.csv")
    return 0


if __name__ == "__main__":
    sys.exit(main())
