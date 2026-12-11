"""단위 작업마다 독립 검증을 거친 뒤에만 다음 단위 작업으로 넘어가게 한다.

용어
- 단위 작업: baseline 이후의 커밋 중 `[P<n>] verify: …`·`[P<n>] gate: …`가 아닌 모든 커밋.
  제목에 Phase 접두를 붙이는 것은 규칙이지만, 접두가 없어도 단위 작업으로 보아 검증을 피할 수 없게 한다.
- 검증 기록: plan/verifications.jsonl의 한 줄. covers에 검증한 단위 작업 커밋을 적는다.

규칙(코드가 강제)
1. 미검증 단위 작업은 '가장 최근 커밋 1개'까지만 허용한다. 2개 이상이면 check 실패
   → 검증 없이 다음 단위 작업을 커밋한 것이다.
2. 미검증 단위 작업이 있으면 다음 커밋은 그것을 덮는 검증 기록을 함께 담아야 한다
   (Claude Code PreToolUse 훅이 `git commit` 직전에 막는다).
3. 미검증 단위 작업이 있으면 게이트 '통과'를 기록할 수 없다.

'독립된 방법'의 뜻: 결과를 만든 경로와 다른 경로로 확인한다. 만든 사람이 쓴 테스트를
다시 돌리는 것(회귀 테스트)만으로는 검증이 아니다. 검증 항목마다 METHODS 중 하나를 적고,
회귀 테스트가 아닌 항목이 하나 이상 있어야 한다.

표준 라이브러리만 쓴다.
"""

from __future__ import annotations

import csv
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOG_PATH = ROOT / "plan" / "verifications.jsonl"
LOG_REL = "plan/verifications.jsonl"

METHODS = {
    "다른 구현 대조": "같은 결과를 다른 라이브러리·다른 코드로 다시 구해 비교 (예: 자체 HWP 판독기 vs pyhwp)",
    "원본 재계산": "산출물이 아니라 원본에서 다시 계산 (예: 파일 해시·건수 재집계)",
    "직접 관찰": "출력·렌더링·화면을 직접 보고 확인 (예: PDF 페이지 이미지)",
    "다른 환경 재현": "깨끗한 체크아웃이나 다른 기기에서 다시 실행 (예: P620)",
    "결함 주입": "일부러 잘못된 입력·상태를 넣어 검사가 실제로 잡는지 확인",
    "출처 재확인": "주장의 근거가 된 원문(법령·문서·페이지)을 다시 읽고 대조",
    "별도 에이전트": "작업 맥락을 모르는 다른 에이전트가 검토",
    "사람 확인": "사람이 직접 보고 판단",
    "회귀 테스트": "기존 테스트 재실행. 이것만으로는 검증으로 인정하지 않음",
}
VERDICTS = ("통과", "수정 후 통과", "실패")
NON_UNIT_RE = re.compile(r"^\[P\d+\] (verify|gate)\b")   # I-091: P10 이상도


def is_unit(subject: str) -> bool:
    """verify·gate 커밋이 아니면 모두 단위 작업(접두 없는 커밋도 포함)."""
    return not NON_UNIT_RE.match(subject)


def load_log(path: str | Path = LOG_PATH) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def parse_log(text: str) -> list[dict]:
    return [json.loads(l) for l in text.splitlines() if l.strip()]


def _known_issue_ids() -> set[str] | None:
    try:
        from . import issues as I
        return {i["id"] for i in I.load()}
    except Exception:
        return None


def record_problems(rec: dict, known_issues: set[str] | None = None) -> list[str]:
    """검증 기록 한 줄의 형식 문제. known_issues가 주어지면 이슈 ID가 대장에 있는지도 본다."""
    p = []
    rid = rec.get("id", "?")
    if rec.get("baseline"):
        return [] if rec.get("commit") else [f"{rid}: baseline에는 commit이 필요"]
    for key in ("id", "date", "covers", "scope", "checks", "verdict", "verifier"):
        if not rec.get(key):
            p.append(f"{rid}: {key}가 없음")
    if rec.get("verdict") not in VERDICTS:
        p.append(f"{rid}: verdict는 {VERDICTS} 중 하나")
    checks = rec.get("checks") or []
    if len(checks) < 2:
        p.append(f"{rid}: 검증 항목이 2개 이상이어야 함")
    for c in checks:
        if c.get("method") not in METHODS:
            p.append(f"{rid}: 알 수 없는 검증 방법 '{c.get('method')}' (허용: {', '.join(METHODS)})")
        if not c.get("what") or not c.get("result") or "pass" not in c:
            p.append(f"{rid}: 검증 항목에 what·result·pass가 모두 있어야 함")
    if checks and all(c.get("method") == "회귀 테스트" for c in checks):
        p.append(f"{rid}: 회귀 테스트만으로는 독립 검증이 아님")
    if rec.get("verdict") in ("통과", "수정 후 통과") and not all(c.get("pass") for c in checks):
        p.append(f"{rid}: 실패한 검증 항목이 있는데 판정이 '{rec.get('verdict')}'임")
    if rec.get("verdict") == "수정 후 통과" and not rec.get("fixes"):
        p.append(f"{rid}: '수정 후 통과'에는 fixes(무엇을 고쳤는지)가 필요")
    # 검증에서 결함을 찾았으면 이슈 대장에 기록돼 있어야 한다(자동 문서화 강제)
    if rec.get("verdict") in ("수정 후 통과", "실패") and not rec.get("issues"):
        p.append(f"{rid}: '{rec.get('verdict')}'에는 issues(plan/issues.jsonl의 이슈 ID)가 필요. "
                 f"python -m ragkit.issues new로 먼저 기록")
    if known_issues is not None:
        for iid in rec.get("issues", []):
            if iid not in known_issues:
                p.append(f"{rid}: 이슈 대장에 없는 ID {iid}")
    return p


def covered(log: list[dict], known_issues: set[str] | None = None) -> set[str]:
    """통과로 덮인 커밋(앞 7자 기준)."""
    out = set()
    for r in log:
        if r.get("verdict") in ("통과", "수정 후 통과") and not record_problems(r, known_issues):
            out |= {c[:7] for c in r.get("covers", [])}
    return out


def baseline(log: list[dict]) -> str | None:
    b = [r["commit"] for r in log if r.get("baseline")]
    return b[0] if b else None


def git_commits(since: str | None, cwd: Path = ROOT) -> list[tuple[str, str]]:
    """since 이후 커밋 (sha, 제목), 오래된 것부터.
    since가 이 저장소 이력에 없으면(이력을 정리한 공개 사본, I-073) 처음부터 센다."""
    if since and subprocess.run(["git", "cat-file", "-e", f"{since}^{{commit}}"], cwd=cwd,
                                capture_output=True).returncode != 0:
        since = None
    rng = f"{since}..HEAD" if since else "HEAD"
    out = subprocess.run(["git", "log", "--reverse", "--format=%H%x09%s", rng], cwd=cwd,
                         capture_output=True, text=True, check=True).stdout
    return [tuple(l.split("\t", 1)) for l in out.splitlines() if "\t" in l]


def unverified(commits: list[tuple[str, str]], log: list[dict],
               known_issues: set[str] | None = None) -> list[tuple[str, str]]:
    cov = covered(log, known_issues if known_issues is not None else _known_issue_ids())
    return [(sha, s) for sha, s in commits if is_unit(s) and sha[:7] not in cov]


def check_log(commits: list[tuple[str, str]], log: list[dict]) -> list[str]:
    known = _known_issue_ids()
    problems = [p for r in log for p in record_problems(r, known)]
    if not baseline(log):
        problems.append("plan/verifications.jsonl에 baseline 기록이 없음")
    pending = unverified(commits, log)
    units = [(sha, s) for sha, s in commits if is_unit(s)]
    # 허용: 미검증은 가장 최근 단위 작업 1개뿐이고, 그 뒤에 다른 단위 작업이 없어야 한다
    if len(pending) > 1 or (pending and units and pending[-1][0] != units[-1][0]):
        names = ", ".join(f"{sha[:7]} {s}" for sha, s in pending)
        problems.append(f"검증 없이 다음 단위 작업으로 넘어감. 미검증: {names}")
    return problems


def committed_log(cwd: Path = ROOT) -> list[dict]:
    """HEAD에 커밋된 검증 기록. 커밋 판단은 이것을 기준으로 한다(I-022: 작업 트리를 읽으면
    스테이징 안 한 기록이 검증된 것으로 취급되고, 정상 검증 커밋이 체크포인트 규칙에 막혔다)."""
    r = subprocess.run(["git", "show", f"HEAD:{LOG_REL}"], cwd=cwd, capture_output=True, text=True)
    return parse_log(r.stdout) if r.returncode == 0 else []


def staged_log(cwd: Path = ROOT) -> list[dict] | None:
    """커밋하려는(스테이징된) verifications.jsonl. 스테이징된 변경이 없으면 None."""
    changed = subprocess.run(["git", "diff", "--cached", "--name-only"], cwd=cwd,
                             capture_output=True, text=True).stdout.split()
    if LOG_REL not in changed:
        return None
    text = subprocess.run(["git", "show", f":{LOG_REL}"], cwd=cwd, capture_output=True, text=True).stdout
    return parse_log(text)


def commit_guard(commits: list[tuple[str, str]], log: list[dict], staged: list[dict] | None) -> str | None:
    """커밋을 막아야 하면 이유를, 괜찮으면 None."""
    pending = unverified(commits, log)
    if not pending:
        return None
    known = _known_issue_ids()
    if staged is not None and not unverified(commits, staged, known):
        bad = [p for r in staged for p in record_problems(r, known)]
        return None if not bad else "검증 기록 형식 오류: " + " / ".join(bad)
    names = ", ".join(f"{sha[:7]} {s}" for sha, s in pending)
    why = ""
    if staged is not None:   # 기록을 올렸지만 인정되지 않은 경우, 그 이유를 알려준다
        bad = [p for r in staged for p in record_problems(r, known)]
        why = "\n올린 검증 기록이 인정되지 않음: " + (" / ".join(bad) if bad else "covers에 미검증 커밋이 빠짐")
    return (f"미검증 단위 작업이 있어 다음 커밋을 막음: {names}{why}\n"
            f"먼저 독립된 방법으로 검증하고, 결과를 {LOG_REL}에 기록해 이 커밋에 함께 스테이징한다 "
            f"(make verify-status, 형식은 plan/evidence/README.md의 '검증 기록').")


def status_line(commits: list[tuple[str, str]], log: list[dict]) -> str:
    pending = unverified(commits, log)
    if not pending:
        return "단위 작업 검증: 미검증 없음. 다음 단위 작업을 시작할 수 있다."
    names = ", ".join(f"{sha[:7]} {s}" for sha, s in pending)
    return f"단위 작업 검증: 미검증 {len(pending)}건({names}). 다음 단위 작업 전에 독립된 방법으로 검증하고 기록한다."


# --- I-073: 규정 원문 발췌가 커밋에 들어가지 않게 한다 -------------------------------------------
# 판단: 추가되는 줄에 코퍼스 원문(색인 청크)과 공백을 뺀 30자 이상이 그대로 겹치면 원문 발췌로 본다.
# 휴리스틱(조문 번호·어미)은 재현율 69%라 쓰지 않는다. 원문이 없는 기기에서는 검사를 건너뛴다.
SRC_WINDOW = 30
SRC_ALLOW = ("data/evalset/", "plan/evidence/P3_", "data/sample_chunks.jsonl")  # v1 기존 파일: 공개 전 이력 정리 대상(I-073)
SRC_INDEX_GLOB = "data/index/*/chunks.jsonl"
SRC_CACHE = ROOT / "data" / "index" / ".source_keys.npy"
_HANGUL = re.compile(r"[가-힣]")


def _window_keys(text: str, window: int = SRC_WINDOW) -> list[int]:
    import hashlib
    n = re.sub(r"\s+", "", text)
    out = []
    for i in range(len(n) - window + 1):
        w = n[i:i + window]
        if _HANGUL.search(w):
            out.append(int.from_bytes(hashlib.blake2b(w.encode(), digest_size=8).digest(), "little", signed=True))
    return out


def source_keys(root: Path = ROOT):
    """코퍼스 원문 30자 창의 해시(정렬된 numpy 배열). 청크 파일이 없으면 None. 청크가 바뀌면 다시 만든다."""
    import numpy as np
    files = sorted(root.glob(SRC_INDEX_GLOB))
    if not files:
        return None
    files_all = files + sorted(root.glob("data/manifests/*.csv"))
    stamp = ";".join(f"{f}:{f.stat().st_size}:{int(f.stat().st_mtime)}" for f in files_all)
    meta = SRC_CACHE.with_suffix(".txt")
    if SRC_CACHE.exists() and meta.exists() and meta.read_text(encoding="utf-8") == stamp:
        return np.load(SRC_CACHE)
    texts = set()
    for f in files:
        for line in f.open(encoding="utf-8"):
            texts.add(json.loads(line).get("text", ""))
    keys = np.unique(np.fromiter((k for t in texts for k in _window_keys(t)), dtype=np.int64))
    # 제목·파일명은 메타데이터(수집 목록에 커밋됨)라 원문으로 치지 않는다: 청크 머리의 제목과 겹치는 창을 뺀다
    meta_txt = [c for f in sorted(root.glob("data/manifests/*.csv"))
                for row in csv.reader(f.open(encoding="utf-8")) for c in row]
    if meta_txt:
        keys = np.setdiff1d(keys, np.fromiter((k for t in meta_txt for k in _window_keys(t)), dtype=np.int64),
                            assume_unique=False)
    np.save(SRC_CACHE, keys)
    meta.write_text(stamp, encoding="utf-8")
    return keys


def source_hits(added: list[tuple[str, str]], keys) -> list[str]:
    """원문과 겹치는 추가 줄이 있는 파일 경로(허용 목록 제외)."""
    import numpy as np
    hits = []
    for path, line in added:
        if path.startswith(SRC_ALLOW) or path in hits:
            continue
        ks = np.array(_window_keys(line), dtype=np.int64)
        if ks.size:
            i = np.searchsorted(keys, ks).clip(max=len(keys) - 1)   # keys는 정렬·중복 제거됨(np.unique)
            if (keys[i] == ks).any():
                hits.append(path)
    return hits


def staged_added_lines(cwd: Path = ROOT) -> list[tuple[str, str]]:
    r = subprocess.run(["git", "diff", "--cached", "-U0", "--no-color", "--no-ext-diff"], cwd=cwd,
                       capture_output=True, text=True, errors="replace")
    out, path = [], None
    for line in r.stdout.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("+") and path:
            out.append((path, line[1:]))
    return out


def source_text_block(cwd: Path = ROOT) -> str | None:
    added = staged_added_lines(cwd)
    if not added:
        return None
    try:
        keys = source_keys(cwd)
    except ImportError:   # numpy 없는 기기: 막지 않고 알린다
        print("[pre-commit] 경고: numpy가 없어 원문 발췌 검사를 건너뜀(I-073)", file=sys.stderr)
        return None
    if keys is None:
        return None
    hits = source_hits(added, keys)
    if not hits:
        return None
    return ("규정 원문 발췌(30자 이상 일치)가 들어간 파일은 커밋하지 않는다(AGENTS.md, I-073): " + ", ".join(hits)
            + "\n원문이 필요한 산출물은 커밋 금지 경로(data/v2/work/ 등)에 두고, 커밋본에는 ID·위치만 남긴다.")


# --- R-120: 제안(선택지·권장안)은 검증 기록을 거친 뒤에만 사람에게 묻는다 ---------------------------
# 기록: plan/proposals.jsonl 한 줄 = 제안 1건. 선택 질문(AskUserQuestion)은 본문에 P-0xx를 적어야 하고,
# 그 기록이 형식을 갖춰야 Claude Code 훅이 질문을 내보낸다.
PROP_REL = "plan/proposals.jsonl"
PROP_PATH = ROOT / PROP_REL
PROP_ID = re.compile(r"\bP-\d{3}\b")
RECOMMEND_KEY = "권장 근거"


def load_proposals(path: Path = PROP_PATH) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def proposal_problems(rec: dict) -> list[str]:
    """제안 기록 형식 점검. 빈 목록이면 통과.
    - 선택지 2개 이상, 선택지마다 검증 1개 이상(전제·수치·실행 가능성을 실제 데이터로 확인)
    - 권장안을 적었으면 선택지 중 하나여야 하고, '권장 근거' 검증(다른 안과 비교)이 1개 이상
    - 검증 방법은 검증 기록과 같은 이름, '회귀 테스트'는 인정하지 않음"""
    rid = rec.get("id", "?")
    out = []
    if not PROP_ID.fullmatch(str(rid)):
        out.append(f"{rid}: id는 P-001 형식")
    if not str(rec.get("question", "")).strip():
        out.append(f"{rid}: question 없음")
    opts = [o.get("label") for o in rec.get("options", []) if isinstance(o, dict)]
    if len(opts) < 2:
        out.append(f"{rid}: 선택지 2개 이상 필요")
    checks = rec.get("checks", [])
    for c in checks:
        m = c.get("method")
        if m not in METHODS or m == "회귀 테스트":
            out.append(f"{rid}: 검증 방법 '{m}'은 인정되지 않음")
        if not str(c.get("what", "")).strip() or not str(c.get("result", "")).strip():
            out.append(f"{rid}: 검증에 what·result 필요")
        if c.get("option") not in opts + [RECOMMEND_KEY]:
            out.append(f"{rid}: 검증 option '{c.get('option')}'이 선택지·'{RECOMMEND_KEY}' 중 하나가 아님")
        if not isinstance(c.get("pass"), bool):
            out.append(f"{rid}: 검증 pass는 true/false")
    for o in opts:
        if not any(c.get("option") == o for c in checks):
            out.append(f"{rid}: 선택지 '{o}'의 검증이 없음")
    rl = rec.get("recommended")
    if rl:
        if rl not in opts:
            out.append(f"{rid}: 권장안 '{rl}'이 선택지에 없음")
        if not any(c.get("option") == RECOMMEND_KEY for c in checks):
            out.append(f"{rid}: 권장안이 정말 나은지 확인한 '{RECOMMEND_KEY}' 검증이 없음")
    return out


def proposal_guard_text(text: str, recs: list[dict]) -> str | None:
    """선택 질문 본문을 보고 막아야 하면 이유, 괜찮으면 None."""
    ids = sorted(set(PROP_ID.findall(text)))
    if not ids:
        return ("선택 질문에 검증된 제안 ID(P-0xx)가 없음. 먼저 각 선택지의 전제·수치·실행 가능성(권장안이면 "
                f"비교 근거까지)을 확인해 {PROP_REL}에 기록하고, 질문 본문에 그 ID를 적는다(R-120).")
    by = {r.get("id"): r for r in recs}
    bad = []
    for i in ids:
        if i not in by:
            bad.append(f"{i}: {PROP_REL}에 기록 없음")
        else:
            bad += proposal_problems(by[i])
    return ("제안 기록이 형식을 갖추지 않음(R-120): " + " / ".join(bad)) if bad else None
