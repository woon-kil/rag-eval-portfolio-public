"""요청 대장: 사람이 한 요청을 '원문 → 해석 → 반영 위치·커밋 → 검증 → 상태'로 추적한다.

- 원본: plan/requests.jsonl, 사람용: plan/REQUESTS.md(render로 생성, 직접 고치지 않음)
- 요청 원문은 채팅에만 있으므로, 요청을 받은 에이전트가 바로 new로 남긴다(원문을 짧게 그대로 인용).

강제 장치
1. phase-check: 형식, '완료'인 요청은 outputs와 verification이 있어야 함, REQUESTS.md 동기화.
2. 체크포인트: 직전 체크포인트 이후의 단위 작업 커밋(verify·gate 제외)이 모두 어떤 요청의 commits에 있어야 한다.
   → 요청과 연결되지 않은 작업은 체크포인트를 통과하지 못한다.

CLI
  python -m ragkit.requests new --text "요청 원문" --interpretation "무엇으로 이해했는지" [--kind 워크플로우]
  python -m ragkit.requests update R-024 [--add-commit abc1234] [--add-output 경로] [--add-verification V9]
                                         [--status 완료] [--note …]
  python -m ragkit.requests list [--open] | render
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "plan" / "requests.jsonl"
MD = ROOT / "plan" / "REQUESTS.md"

KINDS = ("플랜", "구현", "워크플로우", "검증", "데이터", "환경", "질문")
STATUSES = ("진행 중", "완료", "보류", "취소")
REQUIRED = ("id", "date", "kind", "text", "interpretation", "status")


def load(path: str | Path = PATH) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def save(reqs: list[dict], path: str | Path = PATH) -> None:
    Path(path).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in reqs), encoding="utf-8")


def problems(reqs: list[dict]) -> list[str]:
    out = []
    ids = [r.get("id") for r in reqs]
    out += [f"요청 ID 중복: {d}" for d in {x for x in ids if ids.count(x) > 1}]
    for r in reqs:
        rid = r.get("id", "?")
        out += [f"{rid}: {k}가 없음" for k in REQUIRED if not r.get(k)]
        if r.get("kind") not in KINDS:
            out.append(f"{rid}: kind는 {KINDS} 중 하나")
        if r.get("status") not in STATUSES:
            out.append(f"{rid}: status는 {STATUSES} 중 하나")
        if r.get("status") == "완료" and r.get("kind") != "질문":
            if not r.get("outputs"):
                out.append(f"{rid}: '완료'에는 outputs(반영 위치)가 필요")
            if not r.get("verification"):
                out.append(f"{rid}: '완료'에는 verification(검증 기록 ID나 검증 이력 차수)이 필요")
        if r.get("status") in ("보류", "취소") and not r.get("note"):
            out.append(f"{rid}: '{r.get('status')}'에는 note(이유)가 필요")
    return out


def linked_commits(reqs: list[dict]) -> set[str]:
    return {c[:7] for r in reqs for c in r.get("commits", []) if re.fullmatch(r"[0-9a-f]{7,40}", c)}


def unlinked(unit_shas: list[str], reqs: list[dict]) -> list[str]:
    """요청에 연결되지 않은 단위 작업 커밋."""
    linked = linked_commits(reqs)
    return [s for s in unit_shas if s[:7] not in linked]


def next_id(reqs: list[dict]) -> str:
    nums = [int(r["id"].split("-")[1]) for r in reqs if str(r.get("id", "")).startswith("R-")]
    return f"R-{(max(nums) + 1 if nums else 1):03d}"


def status_line(reqs: list[dict]) -> str:
    op = [r for r in reqs if r.get("status") == "진행 중"]
    if not op:
        return "요청: 진행 중인 요청 없음."
    return "요청: 진행 중 " + ", ".join(f"{r['id']} {r['interpretation'][:30]}" for r in op) + " (plan/REQUESTS.md)"


def render_markdown(reqs: list[dict]) -> str:
    def cell(s) -> str:
        if isinstance(s, list):
            s = ", ".join(s)
        return (s or "").replace("|", "\\|").replace("\n", " ")
    op = [r for r in reqs if r.get("status") == "진행 중"]
    out = ["# 요청 대장 (자동 생성)", "",
           "> `plan/requests.jsonl`에서 `make requests-render`로 생성한다. 직접 고치지 않는다.",
           "> 요청 원문은 채팅의 말을 짧게 그대로 옮긴 것이다. 날짜·커밋을 모르는 초기 요청은 그렇게 표시했다.", "",
           f"진행 중 {len(op)}건 · 전체 {len(reqs)}건", "",
           "| ID | 날짜 | 종류 | 상태 | 요청(원문) | 해석 | 반영 위치 | 커밋 | 검증 |",
           "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    out += [f"| {r['id']} | {r['date']} | {r['kind']} | {r['status']} | {cell(r['text'])} | {cell(r['interpretation'])} | "
            f"{cell(r.get('outputs'))} | {cell(r.get('commits'))} | {cell(r.get('verification'))} |" for r in reqs]
    notes = [r for r in reqs if r.get("note")]
    if notes:
        out += ["", "## 메모", ""] + [f"- {r['id']}: {r['note']}" for r in notes]
    return "\n".join(out) + "\n"


def _write(reqs: list[dict]) -> None:
    save(reqs)
    MD.write_text(render_markdown(reqs), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="요청 대장")
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("new")
    n.add_argument("--text", required=True)
    n.add_argument("--interpretation", required=True)
    n.add_argument("--kind", default="워크플로우", choices=KINDS)
    u = sub.add_parser("update")
    u.add_argument("id")
    u.add_argument("--add-commit", action="append", default=[])
    u.add_argument("--add-output", action="append", default=[])
    u.add_argument("--add-verification", action="append", default=[])
    u.add_argument("--status", choices=STATUSES)
    u.add_argument("--note")
    ls = sub.add_parser("list")
    ls.add_argument("--open", action="store_true")
    sub.add_parser("render")
    a = ap.parse_args(argv)
    reqs = load()
    if a.cmd == "new":
        r = {"id": next_id(reqs), "date": _dt.date.today().isoformat(), "kind": a.kind, "text": a.text,
             "interpretation": a.interpretation, "status": "진행 중", "outputs": [], "commits": [], "verification": []}
        reqs.append(r)
        _write(reqs)
        print(f"기록: {r['id']}")
        return 0
    if a.cmd == "update":
        hit = [r for r in reqs if r["id"] == a.id]
        if not hit:
            print(f"[거부] 없는 요청: {a.id}", file=sys.stderr)
            return 2
        r = hit[0]
        for key, vals in (("commits", a.add_commit), ("outputs", a.add_output), ("verification", a.add_verification)):
            r[key] = list(dict.fromkeys(r.get(key, []) + vals))
        if a.status:
            r["status"] = a.status
        if a.note:
            r["note"] = a.note
        bad = problems(reqs)
        if bad:
            print("[거부] " + " / ".join(bad), file=sys.stderr)
            return 2
        _write(reqs)
        print(f"갱신: {a.id} ({r['status']})")
        return 0
    if a.cmd == "list":
        for r in reqs:
            if not a.open or r["status"] == "진행 중":
                print(f"{r['id']} [{r['status']}/{r['kind']}] {r['interpretation']}")
        return 0
    MD.write_text(render_markdown(reqs), encoding="utf-8")
    print(f"생성: {MD.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
