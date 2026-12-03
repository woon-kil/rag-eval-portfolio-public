"""단위 작업 사이클 끝의 체크포인트.

한 사이클 = 단위 작업 커밋 → 검증 커밋(plan/verifications.jsonl) → 체크포인트.
체크포인트는 아래 점검을 모두 통과해야 git 태그 `cp-<Phase>-<번호>`를 HEAD에 찍고 원격에 올린다.
태그 메시지에 점검 결과가 남아, 언제 무엇이 확인됐는지와 되돌아갈 지점이 함께 기록된다.

점검
1. 커밋 안 된 변경 없음            5. 원격(origin)과 HEAD가 같음
2. 테스트 전체 통과                6. 플랜 문서 수정 기록(plan/doc_edits.jsonl)의 최신 rev ≤ state.json synced_rev
3. phase-check(기준·PLAN.md·이슈·ISSUES.md·검증 기록)   7. 환경 점검(doctor)
4. 미검증 작업 0건                 8. 직전 체크포인트 이후 단위 작업이 모두 요청 대장(plan/requests.jsonl)에 연결됨

강제: 미검증 작업이 없는데 직전 체크포인트 이후 커밋이 있으면(사이클이 끝났는데 체크포인트가 없으면)
pre-commit 훅이 다음 커밋을 막는다(ragkit.plan commit-guard).

사용: python -m ragkit.checkpoint [--dry-run] | status | doc-edit --rev N --what …
플랜 문서(claude.ai)를 고친 에이전트는 바로 doc-edit로 rev를 남긴다(에이전트·코드가 문서를 읽을 수 없어 대신 남기는 기록).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOC_EDITS = ROOT / "plan" / "doc_edits.jsonl"
TAG_PREFIX = "cp-"


def _git(*args: str, check: bool = True) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=check).stdout.strip()


def latest() -> tuple[str, str] | None:
    """HEAD에 이어진(merged) 체크포인트 중 가장 최근 것 (태그, sha)."""
    tags = _git("tag", "--list", f"{TAG_PREFIX}*", "--merged", "HEAD", "--sort=-creatordate").splitlines()
    if not tags:
        return None
    return tags[0], _git("rev-list", "-n", "1", tags[0])


def commits_since_checkpoint() -> list[str]:
    cp = latest()
    rng = f"{cp[1]}..HEAD" if cp else "HEAD"
    return _git("rev-list", rng).splitlines() if cp else []


def needs_checkpoint(since: list[str], pending: list) -> bool:
    """사이클이 끝났는데(미검증 0) 직전 체크포인트 이후 커밋이 남아 있으면 True."""
    return bool(since) and not pending


def doc_edit_problem(state: dict, edits: list[dict]) -> str | None:
    if not edits:
        return None
    last = max(int(e["rev"]) for e in edits)
    synced = int(state["source_doc"]["synced_rev"])
    if last > synced:
        return f"플랜 문서를 rev {last}까지 고쳤는데 state.json synced_rev가 {synced}임: 기준 대조 후 synced_rev 갱신"
    return None


def load_doc_edits() -> list[dict]:
    if not DOC_EDITS.exists():
        return []
    return [json.loads(l) for l in DOC_EDITS.read_text(encoding="utf-8").splitlines() if l.strip()]


def run_checks() -> list[tuple[str, bool, str]]:
    from . import verify as V
    from .plan import load_state

    out: list[tuple[str, bool, str]] = []
    dirty = _git("status", "--porcelain")
    out.append(("커밋 안 된 변경 없음", not dirty, dirty.replace("\n", "; ")[:200] or "깨끗함"))

    t = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=ROOT,
                       capture_output=True, text=True, env={**__import__("os").environ, "PYTHONDONTWRITEBYTECODE": "1"})
    tail = [l for l in t.stdout.splitlines() if "passed" in l or "failed" in l or "error" in l]
    out.append(("테스트 전체 통과", t.returncode == 0, tail[-1] if tail else t.stdout[-200:]))

    pc = subprocess.run([sys.executable, "-m", "ragkit.plan", "check"], cwd=ROOT, capture_output=True, text=True,
                        env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")})
    out.append(("phase-check", pc.returncode == 0, (pc.stdout + pc.stderr).strip().replace("\n", "; ")[:300]))

    log = V.load_log()
    pending = V.unverified(V.git_commits(V.baseline(log)), log)
    out.append(("미검증 작업 0건", not pending, ", ".join(f"{s[:7]} {m}" for s, m in pending) or "없음"))

    _git("fetch", "-q", "origin", check=False)
    head, remote = _git("rev-parse", "HEAD"), _git("rev-parse", "@{u}", check=False)
    out.append(("원격과 동기화", head == remote, f"HEAD {head[:7]} / origin {remote[:7] or '?'}"))

    prob = doc_edit_problem(load_state(), load_doc_edits())
    out.append(("플랜 문서 동기화 기준", prob is None, prob or "문서 수정 기록과 synced_rev 일치"))

    from . import requests as REQ
    cp = latest()
    if cp:
        since = [l.split(" ", 1) for l in _git("log", "--format=%H %s", f"{cp[1]}..HEAD").splitlines()]
        units = [sha for sha, subj in since if V.is_unit(subj)]
        miss = REQ.unlinked(units, REQ.load())
        out.append(("작업이 요청에 연결됨", not miss, ("연결 안 된 커밋: " + ", ".join(m[:7] for m in miss)) if miss
                    else f"체크포인트 이후 단위 작업 {len(units)}개 모두 연결"))
    else:
        out.append(("작업이 요청에 연결됨", True, "직전 체크포인트 없음(첫 체크포인트)"))

    dr = subprocess.run([sys.executable, "-m", "ragkit.doctor"], cwd=ROOT, capture_output=True, text=True,
                        env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")})
    out.append(("환경 점검", dr.returncode == 0, (dr.stdout.strip().splitlines() or [""])[-1]))
    return out


def next_tag(phase: str) -> str:
    n = len(_git("tag", "--list", f"{TAG_PREFIX}{phase}-*").splitlines())
    return f"{TAG_PREFIX}{phase}-{n + 1:03d}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="단위 작업 사이클 체크포인트")
    ap.add_argument("command", nargs="?", default="create", choices=["create", "status", "doc-edit"])
    ap.add_argument("--rev", type=int, help="doc-edit: 고친 뒤 플랜 문서의 rev")
    ap.add_argument("--what", default="", help="doc-edit: 무엇을 고쳤는지")
    ap.add_argument("--dry-run", action="store_true", help="점검만 하고 태그를 만들지 않음")
    a = ap.parse_args(argv)
    if a.command == "doc-edit":
        if not a.rev or not a.what:
            print("--rev와 --what이 필요하다", file=sys.stderr)
            return 2
        import datetime as dt
        with DOC_EDITS.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"rev": a.rev, "date": dt.date.today().isoformat(), "what": a.what},
                               ensure_ascii=False) + "\n")
        print(f"플랜 문서 수정 기록: rev {a.rev}")
        return 0
    if a.command == "status":
        from . import verify as V
        cp = latest()
        log = V.load_log()
        pending = V.unverified(V.git_commits(V.baseline(log)), log)
        since = commits_since_checkpoint()
        print(f"직전 체크포인트: {cp[0] + ' (' + cp[1][:7] + ')' if cp else '없음'} · 이후 커밋 {len(since)}개 · 미검증 {len(pending)}건")
        if needs_checkpoint(since, pending):
            print("사이클이 끝났다: make checkpoint를 실행해야 다음 커밋이 가능하다")
        return 0
    from .plan import load_state
    results = run_checks()
    for name, ok, detail in results:
        print(f"  {'통과' if ok else '실패'} {name}: {detail}")
    if not all(ok for _, ok, _ in results):
        print("체크포인트 거부: 실패 항목을 고친 뒤 다시 실행", file=sys.stderr)
        return 1
    tag = next_tag(load_state()["current_phase"])
    if a.dry_run:
        print(f"점검 통과(dry-run). 만들 태그: {tag}")
        return 0
    msg = "체크포인트\n\n" + "\n".join(f"- {n}: {d}" for n, _, d in results)
    _git("tag", "-a", tag, "-m", msg)
    push = subprocess.run(["git", "push", "-q", "origin", tag], cwd=ROOT, capture_output=True, text=True)
    print(f"체크포인트 {tag} @ {_git('rev-parse', '--short', 'HEAD')}" + ("" if push.returncode == 0 else
          f" (태그 push 실패: {push.stderr.strip()[:120]})"))
    return 0 if push.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
