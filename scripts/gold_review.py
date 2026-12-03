"""정답 Markdown 사람 대조 화면 생성(R-032).

    python scripts/gold_review.py build    # data/gold/review.html 생성(원문 파생물이라 커밋하지 않음)
    python scripts/gold_review.py summary  # 내려받은 data/gold/review.json 집계
    python scripts/gold_review.py check    # 동결본(gold.lock.json)과 정답 파일 해시 대조. 다르면 종료 코드 1

화면: 왼쪽 쪽 이미지, 오른쪽 정답 초안(표는 표로 그려 보이고, 원문 Markdown도 펼쳐 볼 수 있음).
쪽마다 맞음/틀림과 메모를 남기고 '결과 내려받기'로 review.json을 받는다(브라우저에도 자동 보관).
"""
from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GOLD = ROOT / "data/gold"


def md_to_html(md: str) -> str:
    out, lines, i = [], md.split("\n"), 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                if not lines[i].startswith("| ---"):
                    rows.append([c.strip() for c in re.split(r"(?<!\\)\|", lines[i])[1:-1]])
                i += 1
            body = "".join(
                "<tr>" + "".join(f"<{'th' if r == 0 else 'td'}>{html.escape(c)}</{'th' if r == 0 else 'td'}>"
                                 for c in row) + "</tr>" for r, row in enumerate(rows))
            out.append(f"<table>{body}</table>")
            continue
        if line.strip():
            out.append(f"<p>{html.escape(line)}</p>")
        i += 1
    return "\n".join(out)


def build(md_dir: str = "md", out_name: str = "review.html", note: str = "") -> Path:
    """md_dir에 있는 쪽만 대조 화면에 넣는다(gold-v2는 md_v2: 바뀐 쪽만)."""
    sel = json.loads((GOLD / "selection.json").read_text(encoding="utf-8"))
    notes = dict(l.split("\t", 1) for l in (GOLD / "notes.tsv").read_text(encoding="utf-8").splitlines() if "\t" in l)
    pages = []
    for d in sel["docs"]:
        for p in d.get("pages", []):
            key = f"{d['doc_id']}_p{p}"
            if not (GOLD / md_dir / f"{key}.md").exists():
                continue
            md = (GOLD / md_dir / f"{key}.md").read_text(encoding="utf-8")
            pages.append({"key": key, "ext": d["ext"], "org": d["org"], "title": d["title"], "page": p,
                          "img": f"pages/{key}.png", "html": md_to_html(md), "md": md,
                          "note": note or notes.get(key, "")})
    tpl = (Path(__file__).parent / "gold_review_template.html").read_text(encoding="utf-8")
    out = GOLD / out_name
    if out_name != "review.html":
        tpl = tpl.replace("<title>정답 Markdown 대조</title>", "<title>정답 Markdown 대조 v2</title>")
    out.write_text(tpl.replace("__PAGES__", json.dumps(pages, ensure_ascii=False).replace("</", "<\\/")), encoding="utf-8")
    print(out, len(pages), "쪽")
    return out


def summary(name: str = "review.json") -> None:
    r = json.loads((GOLD / name).read_text(encoding="utf-8"))
    ok = [k for k, v in r.items() if v.get("verdict") == "ok"]
    bad = {k: v.get("memo", "") for k, v in r.items() if v.get("verdict") == "wrong"}
    print(f"맞음 {len(ok)} · 틀림 {len(bad)}")
    for k, m in bad.items():
        print(" 틀림", k, m)


def lock_files(lock: dict) -> dict[str, tuple[str, str]]:
    """동결본의 쪽 → (정답 파일 상대 경로, sha256). v1은 md/만, v2부터는 쪽마다 경로를 적는다."""
    if "files" in lock:
        return {k: (v["path"], v["sha256"]) for k, v in lock["files"].items()}
    return {k: (f"md/{k}.md", h) for k, h in lock["files_sha256"].items()}


def lock_path(version: str, gold: Path = GOLD) -> Path:
    return gold / ("gold.lock.json" if version == "gold-v1" else f"{version}.lock.json")


def check(gold: Path = GOLD, version: str = "gold-v1") -> bool:
    import hashlib
    lock = json.loads(lock_path(version, gold).read_text(encoding="utf-8"))
    files = lock_files(lock)
    bad = [k for k, (rel, h) in files.items()
           if not (gold / rel).exists() or hashlib.sha256((gold / rel).read_bytes()).hexdigest() != h]
    print(f"{lock['version']}: {len(files) - len(bad)}/{len(files)} 일치", *bad)
    if bad:
        sys.exit(1)
    return True


if __name__ == "__main__":
    cmd, *rest = sys.argv[1:]
    if cmd == "build-v2":
        build("md_v2", "review_v2.html", "gold-v2: 글자는 v1 그대로, 표의 행·칸 경계만 원본 파일의 표 구조로 바꿈. "
              "글자가 아니라 표 나눔(행·칸·병합)이 원본 서식과 같은지 보세요")
    elif cmd == "summary-v2":
        summary("review_v2.json")
    elif cmd == "check":
        check(version=rest[0] if rest else "gold-v1")
    else:
        {"build": build, "summary": summary, "check": check}[cmd]()
