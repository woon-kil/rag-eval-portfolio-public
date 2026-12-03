"""이슈 대장: 작업 중 드러난 문제를 생기는 즉시 기록한다.

- 원본: plan/issues.jsonl (한 줄 = 이슈 하나, 고칠 때는 해당 줄을 갱신)
- 사람용: plan/ISSUES.md (render로 생성, 직접 고치지 않음. 다르면 phase-check 실패)

자동 문서화 장치
1. 검증 기록의 판정이 '수정 후 통과'·'실패'면 issues에 이슈 ID가 있어야 한다(ragkit.verify가 검사,
   pre-commit 훅이 막음). 검증에서 찾은 결함이 기록 없이 지나가지 않는다.
2. 상태가 '열림'이고 심각도가 '높음'인 이슈가 있으면 게이트 '통과'를 기록할 수 없다.
3. 세션 시작 상태에 열린 이슈 수를 보여준다.

CLI
  python -m ragkit.issues new --title … --kind 결함 --severity 중간 --symptom … [--cause …] [--impact …]
                              [--found-in V3|커밋] [--status 열림]
  python -m ragkit.issues resolve I-012 --resolution "6e03bb4: 상자 안을 다시 걷도록 수정" [--status 해결]
  python -m ragkit.issues list [--open]
  python -m ragkit.issues render

표준 라이브러리만 쓴다.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ISSUES_PATH = ROOT / "plan" / "issues.jsonl"
ISSUES_MD = ROOT / "plan" / "ISSUES.md"
ISSUES_REL = "plan/issues.jsonl"

KINDS = ("결함", "데이터 품질", "환경", "주장 정정", "프로세스", "설계 한계")
SEVERITIES = ("높음", "중간", "낮음")
STATUSES = ("열림", "해결", "보류", "의도된 한계")
REQUIRED = ("id", "date", "phase", "title", "kind", "severity", "status", "symptom")


def load(path: str | Path = ISSUES_PATH) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def save(issues: list[dict], path: str | Path = ISSUES_PATH) -> None:
    Path(path).write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in issues), encoding="utf-8")


def problems(issues: list[dict]) -> list[str]:
    out = []
    ids = [i.get("id") for i in issues]
    for dup in {x for x in ids if ids.count(x) > 1}:
        out.append(f"이슈 ID 중복: {dup}")
    for i in issues:
        iid = i.get("id", "?")
        for k in REQUIRED:
            if not i.get(k):
                out.append(f"{iid}: {k}가 없음")
        if i.get("kind") not in KINDS:
            out.append(f"{iid}: kind는 {KINDS} 중 하나")
        if i.get("severity") not in SEVERITIES:
            out.append(f"{iid}: severity는 {SEVERITIES} 중 하나")
        if i.get("status") not in STATUSES:
            out.append(f"{iid}: status는 {STATUSES} 중 하나")
        if i.get("status") in ("해결", "보류", "의도된 한계") and not i.get("resolution"):
            out.append(f"{iid}: '{i.get('status')}'에는 resolution(무엇을 했는지·왜인지)이 필요")
    return out


def blocking(issues: list[dict]) -> list[dict]:
    """게이트 통과를 막는 이슈: 열림 + 높음."""
    return [i for i in issues if i.get("status") == "열림" and i.get("severity") == "높음"]


def open_issues(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i.get("status") == "열림"]


def next_id(issues: list[dict]) -> str:
    nums = [int(i["id"].split("-")[1]) for i in issues if str(i.get("id", "")).startswith("I-")]
    return f"I-{(max(nums) + 1 if nums else 1):03d}"


def status_line(issues: list[dict]) -> str:
    op = open_issues(issues)
    hi = blocking(issues)
    if not op:
        return "이슈: 열린 이슈 없음."
    head = ", ".join(f"{i['id']} {i['title']}" for i in hi) if hi else ""
    return (f"이슈: 열림 {len(op)}건(높음 {len(hi)}건{': ' + head if head else ''}). "
            f"높음 이슈가 열려 있으면 게이트 통과 불가. 목록: plan/ISSUES.md")


def render_markdown(issues: list[dict]) -> str:
    def cell(s: str) -> str:
        return (s or "").replace("|", "\\|").replace("\n", " ")
    op = open_issues(issues)
    out = ["# 이슈 대장 (자동 생성)", "",
           "> `plan/issues.jsonl`에서 `make issues-render`로 생성한다. 직접 고치지 않는다.", "",
           f"열림 {len(op)}건 · 높음 {len(blocking(issues))}건 · 전체 {len(issues)}건", "",
           "## 열린 이슈", ""]
    rows = sorted(op, key=lambda i: (SEVERITIES.index(i["severity"]), i["id"]))
    if rows:
        out += ["| ID | 심각도 | 종류 | 제목 | 증상 | 영향 | 발견 |", "| --- | --- | --- | --- | --- | --- | --- |"]
        out += [f"| {i['id']} | {i['severity']} | {i['kind']} | {cell(i['title'])} | {cell(i['symptom'])} | "
                f"{cell(i.get('impact', ''))} | {cell(i.get('found_in', ''))} |" for i in rows]
    else:
        out.append("없음")
    out += ["", "## 전체 이력", "",
            "| ID | 날짜 | Phase | 상태 | 심각도 | 종류 | 제목 | 원인 | 처리 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    out += [f"| {i['id']} | {i['date']} | {i['phase']} | {i['status']} | {i['severity']} | {i['kind']} | "
            f"{cell(i['title'])} | {cell(i.get('cause', ''))} | {cell(i.get('resolution', ''))} |"
            for i in sorted(issues, key=lambda i: i["id"])]
    return "\n".join(out) + "\n"


def _current_phase() -> str:
    try:
        return json.loads((ROOT / "plan" / "state.json").read_text(encoding="utf-8"))["current_phase"]
    except Exception:
        return "?"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="이슈 대장")
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new")
    n.add_argument("--title", required=True)
    n.add_argument("--kind", required=True, choices=KINDS)
    n.add_argument("--severity", required=True, choices=SEVERITIES)
    n.add_argument("--symptom", required=True)
    n.add_argument("--cause", default="")
    n.add_argument("--impact", default="")
    n.add_argument("--found-in", default="")
    n.add_argument("--status", default="열림", choices=STATUSES)
    n.add_argument("--resolution", default="")
    r = sub.add_parser("resolve")
    r.add_argument("id")
    r.add_argument("--resolution", required=True)
    r.add_argument("--status", default="해결", choices=STATUSES)
    ls = sub.add_parser("list")
    ls.add_argument("--open", action="store_true")
    sub.add_parser("render")
    a = ap.parse_args(argv)
    issues = load()
    if a.cmd == "new":
        rec = {"id": next_id(issues), "date": _dt.date.today().isoformat(), "phase": _current_phase(),
               "title": a.title, "kind": a.kind, "severity": a.severity, "status": a.status,
               "symptom": a.symptom, "cause": a.cause, "impact": a.impact, "found_in": a.found_in,
               "resolution": a.resolution}
        bad = problems(issues + [rec])
        if bad:
            print("[거부] " + " / ".join(bad), file=sys.stderr)
            return 2
        issues.append(rec)
        save(issues)
        ISSUES_MD.write_text(render_markdown(issues), encoding="utf-8")
        print(f"기록: {rec['id']} {rec['title']}")
        return 0
    if a.cmd == "resolve":
        hit = [i for i in issues if i["id"] == a.id]
        if not hit:
            print(f"[거부] 없는 이슈: {a.id}", file=sys.stderr)
            return 2
        hit[0]["status"], hit[0]["resolution"] = a.status, a.resolution
        hit[0]["resolved_date"] = _dt.date.today().isoformat()
        save(issues)
        ISSUES_MD.write_text(render_markdown(issues), encoding="utf-8")
        print(f"갱신: {a.id} → {a.status}")
        return 0
    if a.cmd == "list":
        for i in (open_issues(issues) if a.open else issues):
            print(f"{i['id']} [{i['status']}/{i['severity']}/{i['kind']}] {i['title']}")
        return 0
    ISSUES_MD.write_text(render_markdown(issues), encoding="utf-8")
    print(f"생성: {ISSUES_MD.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
