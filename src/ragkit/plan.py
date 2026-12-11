"""기준 문서(plan/state.json) 기반 작업 진행 관리.

- status: 현재 Phase, 진입 게이트, 산출물·성공 기준, 남은 조건을 보여준다
  (Claude Code SessionStart 훅이 세션 시작 시 이 출력을 컨텍스트에 넣는다).
- check: 상태 파일의 정합성을 검사한다. 실패하면 종료 코드 1.
- render: 상태 파일로 plan/PLAN.md를 만든다. 손으로 고치지 않는다.
- require_test_split: test split 실행 허가 여부를 확인한다(runner가 호출).
- review: 다음 게이트 판정 자료(성공 기준별 측정값·충족 여부)와 사람에게 물을 질문 한 줄을 만든다.
- decide: 사람의 답(통과/보류/실패)을 게이트 기록에 남기고, 통과면 Phase를 넘긴 뒤 PLAN.md 생성과 검사까지 한다.
- allow-test: 버전의 마지막 Phase(P4, P8, P12)에서 사람의 승인을 받아 test split 실행을 허가한다.
- revoke-test: test를 1회 돌린 뒤 허가를 끈다(승인 기록은 history로). 프로젝트 종료 통과 때도 자동으로 끈다.
- 재개: '프로젝트 종료' 뒤 다음 Phase 진입 통과는 reopens로 종료 기록을 가리키고, 이전 버전의 test 허가를 거둔다.
- verify-status / commit-guard: 단위 작업별 독립 검증 강제(ragkit.verify 참고).

사람은 채팅에서 질문 하나에 답만 한다. 파일 수정·명령 실행·문서 기록은 에이전트가 이 명령으로 한다.

표준 라이브러리만 쓴다. 의존성 설치 전에도 훅이 동작해야 하기 때문이다.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from . import issues as ISS
from . import requests as REQ
from . import verify as V

ROOT = Path(__file__).resolve().parents[2]
STATE_PATH = ROOT / "plan" / "state.json"
PLAN_MD_PATH = ROOT / "plan" / "PLAN.md"
EVIDENCE_DIR = ROOT / "plan" / "evidence"
PHASE_ORDER = ["P0", "P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8",
               "P9", "P10", "P11", "P12"]   # v1: P0~P4, v2: P5~P8, v3: P9~P12
TEST_PHASES = ("P4", "P8", "P12")   # 버전마다 마지막 Phase에서만 test split을 허가한다
VERDICTS = ("통과", "보류", "실패")


class PlanError(RuntimeError):
    """기준 문서가 허락하지 않는 작업."""


def load_state(path: str | Path = STATE_PATH) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _phase(state: dict, pid: str) -> dict:
    for p in state["phases"]:
        if p["id"] == pid:
            return p
    raise PlanError(f"정의되지 않은 Phase: {pid}")


def entry_gate(state: dict, pid: str) -> dict | None:
    """해당 Phase의 '진입' 게이트 중 통과된 마지막 기록."""
    passed = [g for g in state["gates"] if g["phase"] == pid and g["gate"].endswith("진입") and g["verdict"] == "통과"]
    return passed[-1] if passed else None


def save_state(state: dict, path: str | Path = STATE_PATH) -> None:
    Path(path).write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def next_phase(state: dict) -> str | None:
    i = PHASE_ORDER.index(state["current_phase"]) + 1
    return PHASE_ORDER[i] if i < len(PHASE_ORDER) else None


def load_evidence(phase: str, evidence_dir: str | Path = EVIDENCE_DIR) -> dict | None:
    """에이전트가 측정해 남긴 성공 기준별 증거. plan/evidence/<phase>.json"""
    f = Path(evidence_dir) / f"{phase}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


def evidence_rows(state: dict, evidence: dict | None) -> list[dict]:
    """현재 Phase 성공 기준마다 {criterion, measured, met, source}. 증거가 없으면 met=None."""
    items = {it["criterion"]: it for it in (evidence or {}).get("items", [])}
    rows = []
    for crit in _phase(state, state["current_phase"])["success"]:
        it = items.get(crit)
        rows.append({"criterion": crit, "measured": it.get("measured", "") if it else "",
                     "met": it.get("met") if it else None, "source": it.get("source", "") if it else ""})
    return rows


def review_text(state: dict, evidence: dict | None, pending: list | None = None,
                blockers: list | None = None) -> str:
    """pending: 미검증 단위 작업 목록. None이면 git에서 읽는다(테스트는 명시적으로 넘긴다)."""
    cur, nxt = state["current_phase"], next_phase(state)
    rows = evidence_rows(state, evidence)
    met = sum(1 for r in rows if r["met"] is True)
    mark = {True: "충족", False: "미달", None: "증거 없음"}
    lines = [f"[게이트 판정 요청] {nxt or '종료'} 진입 — {cur} 성공 기준 {met}/{len(rows)} 충족"]
    if evidence and evidence.get("collected_at"):
        lines.append(f"증거 수집: {evidence['collected_at']}")
    for i, r in enumerate(rows, 1):
        detail = f" — {r['measured']}" if r["measured"] else ""
        src = f" (근거: {r['source']})" if r["source"] else ""
        lines.append(f"{i}. [{mark[r['met']]}] {r['criterion']}{detail}{src}")
    if pending is None:
        vs = _verify_state()
        pending = V.unverified(*vs) if vs else []
    if pending:
        lines.append("미검증 단위 작업: " + ", ".join(f"{sha[:7]} {s}" for sha, s in pending)
                     + " → 검증 기록 전에는 통과를 기록할 수 없다.")
    if blockers is None:
        blockers = ISS.blocking(ISS.load())
    if blockers:
        lines.append("열린 높음 이슈: " + ", ".join(f"{i['id']} {i['title']}" for i in blockers)
                     + " → 해결하거나 사람이 '보류'로 정하기 전에는 통과를 기록할 수 없다.")
    if met == len(rows) and not pending and not blockers:
        lines.append("권고: 통과. 모든 성공 기준을 증거로 충족했다.")
    else:
        lines.append("권고: 보류. 미달·증거 없음 항목을 채운 뒤 다시 요청한다. "
                     "그래도 통과로 정하면 이유를 함께 받아 기록한다.")
    lines.append(f"질문: {nxt} 진입을 통과/보류/실패 중 무엇으로 할까요?" if nxt else "질문: 프로젝트를 종료할까요?")
    return "\n".join(lines)


def decide(state: dict, verdict: str, decider: str, evidence: dict | None,
           reason: str = "", today: str | None = None) -> dict:
    """사람의 판정을 기록한 새 state를 돌려준다(원본은 바꾸지 않음)."""
    import copy
    import datetime as _dt
    if verdict not in VERDICTS:
        raise PlanError(f"판정은 {VERDICTS} 중 하나: {verdict}")
    if not decider.strip():
        raise PlanError("결정자(누가, 언제, 어떤 말로)가 필요하다")
    nxt = next_phase(state)
    if nxt is None and closing_gate(state):
        raise PlanError("프로젝트 종료 판정이 이미 기록돼 있다")
    closed = closing_gate(state)   # 종료된 버전을 다음 Phase로 다시 여는 판정인지
    rows = evidence_rows(state, evidence)
    unmet = [r["criterion"] for r in rows if r["met"] is not True]
    if verdict == "통과" and unmet and not reason.strip():
        raise PlanError("성공 기준 미충족 항목이 있어 통과에는 이유가 필요하다(--reason): " + "; ".join(unmet))
    new = copy.deepcopy(state)
    ev = [f"{r['criterion']}: {r['measured'] or '증거 없음'}" + ("" if r["met"] else " (미충족)") for r in rows]
    # 마지막 Phase(I-064): 다음 Phase가 없으면 '프로젝트 종료' 판정으로 기록한다(phase는 현재 Phase)
    gate = {"gate": f"{nxt} 진입" if nxt else CLOSING_GATE, "phase": nxt or state["current_phase"],
            "date": today or _dt.date.today().isoformat(),
            "verdict": verdict, "decider": decider, "evidence": ev}
    if reason.strip():
        gate["open"] = [f"예외 사유: {reason.strip()}"] if verdict == "통과" else [reason.strip()]
    if nxt and closed:
        # 재개: 종료 기록은 지우지 않고, 이 진입 게이트가 어떤 종료를 다시 여는지 남긴다
        gate["reopens"] = f"{CLOSING_GATE} ({closed['phase']}, {closed['date']})"
    new["gates"].append(gate)
    if verdict == "통과" and nxt:
        new["current_phase"] = nxt
        if closed:
            # 이전 버전의 test 허가는 새 버전에 넘기지 않는다. 승인 기록은 history로 옮긴다.
            ts = new["test_split"]
            old = {k: ts[k] for k in ("approved_by", "approved_at") if k in ts}
            if old:
                ts.setdefault("history", []).append({"phase": closed["phase"], **old})
            ts.update({"allowed": False, "approved_by": "", "approved_at": ""})
    if verdict == "통과" and nxt and not closed and state["current_phase"] in TEST_PHASES and new["test_split"].get("allowed"):
        # 버전 마지막 Phase에서 종료 기록 없이 다음 버전으로 넘어갈 때도 test 허가는 넘기지 않는다
        new = revoke_test(new, f"다음 버전 진입({decider})", today)
    if verdict == "통과" and not nxt and new["test_split"].get("allowed"):
        # 프로젝트 종료: test는 이미 1회 돌렸으므로 허가를 끈다(승인 기록은 history로)
        new = revoke_test(new, f"프로젝트 종료 판정({decider})", today)
    return new


def revoke_test(state: dict, decider: str, today: str | None = None) -> dict:
    """test 허가를 끈다. 승인 기록은 지우지 않고 history로 옮긴다(test는 1회만)."""
    import copy
    import datetime as _dt
    if not state.get("test_split", {}).get("allowed"):
        raise PlanError("test split 허가가 이미 꺼져 있다")
    if not decider.strip():
        raise PlanError("결정자가 필요하다")
    new = copy.deepcopy(state)
    ts = new["test_split"]
    old = {k: ts[k] for k in ("approved_by", "approved_at") if ts.get(k)}
    ts.setdefault("history", []).append({"phase": state["current_phase"], **old,
                                         "revoked_by": decider,
                                         "revoked_at": today or _dt.date.today().isoformat()})
    ts.update({"allowed": False, "approved_by": "", "approved_at": ""})
    return new


CLOSING_GATE = "프로젝트 종료"


def closing_gate(state: dict, phase: str | None = None) -> dict | None:
    """해당 Phase(기본: 현재 Phase) 뒤 '프로젝트 종료' 통과 기록(I-064).
    v1 종료(P4)는 v2 마지막 Phase(P8)의 종료로 세지 않는다."""
    ph = phase or state["current_phase"]
    done = [g for g in state["gates"]
            if g["gate"] == CLOSING_GATE and g["verdict"] == "통과" and g["phase"] == ph]
    return done[-1] if done else None


def allow_test(state: dict, decider: str, today: str | None = None) -> dict:
    import copy
    import datetime as _dt
    if state["current_phase"] not in TEST_PHASES:
        raise PlanError(f"test split은 {'/'.join(TEST_PHASES)}에서만 허가한다(현재 {state['current_phase']})")
    if not decider.strip():
        raise PlanError("결정자가 필요하다")
    new = copy.deepcopy(state)
    new["test_split"].update({"allowed": True, "approved_by": decider,
                              "approved_at": today or _dt.date.today().isoformat()})
    return new


def _verify_state() -> tuple[list, list] | None:
    """(커밋 목록, 검증 기록). git을 쓸 수 없으면 None."""
    try:
        log = V.load_log()
        return V.git_commits(V.baseline(log)), log
    except Exception:
        return None


def check(state: dict) -> list[str]:
    """정합성 문제 목록. 비어 있으면 통과."""
    problems: list[str] = []
    ids = [p["id"] for p in state["phases"]]
    if ids != PHASE_ORDER:
        problems.append(f"Phase 순서가 {PHASE_ORDER}와 다름: {ids}")
    cur = state.get("current_phase")
    if cur not in ids:
        problems.append(f"current_phase '{cur}'가 정의된 Phase가 아님")
    elif entry_gate(state, cur) is None:
        problems.append(f"current_phase {cur}의 진입 게이트 '통과' 기록이 없음: 게이트 판정 없이 Phase를 시작함")
    for g in state["gates"]:
        for key in ("gate", "phase", "date", "verdict", "decider", "evidence"):
            if not g.get(key):
                problems.append(f"게이트 기록 '{g.get('gate', '?')}'에 {key}가 없음")
        if g.get("phase") not in ids:
            problems.append(f"게이트 '{g.get('gate')}'의 phase '{g.get('phase')}'가 정의되지 않음")
        if g.get("verdict") not in ("통과", "보류", "실패"):
            problems.append(f"게이트 '{g.get('gate')}'의 verdict는 통과/보류/실패 중 하나여야 함")
    # 이후 Phase의 진입 게이트가 현재 Phase보다 앞서 통과돼 있으면 안 된다
    if cur in ids:
        for later in PHASE_ORDER[PHASE_ORDER.index(cur) + 1:]:
            if entry_gate(state, later):
                problems.append(f"{later} 진입 게이트가 통과됐는데 current_phase가 {cur}임")
    c = state.get("criteria", {})
    for ph, floor, mn in (("P1", "teds_floor", "teds_min"), ("P1", "numeric_recall_floor", "numeric_recall_min"),
                          ("P2", "judge_kappa_floor", "judge_kappa_min")):
        if c.get(ph, {}).get(floor, 0) >= c.get(ph, {}).get(mn, 1):
            problems.append(f"criteria.{ph}.{floor}가 {mn}보다 크거나 같음")
    ts = state.get("test_split", {})
    if ts.get("allowed") and cur in ids and cur not in TEST_PHASES:
        i = PHASE_ORDER.index(cur)
        end = next(t for t in TEST_PHASES if PHASE_ORDER.index(t) > i)
        where = "P4 이전" if end == "P4" else f"{'v2' if end == 'P8' else 'v3'} 진행 중({end} 이전)"
        problems.append(f"test_split.allowed가 true인데 current_phase가 {where}임")
    # 재개: 종료 기록 뒤의 다음 Phase 진입 '통과'에는 어떤 종료를 다시 여는지(reopens)가 있어야 한다
    for cg in [g for g in state["gates"] if g.get("gate") == CLOSING_GATE and g.get("verdict") == "통과"]:
        if cg.get("phase") not in ids:
            continue
        after = PHASE_ORDER[PHASE_ORDER.index(cg["phase"]) + 1:PHASE_ORDER.index(cg["phase"]) + 2]
        for g in state["gates"]:
            if after and g.get("phase") == after[0] and g.get("gate", "").endswith("진입") \
                    and g.get("verdict") == "통과" and not g.get("reopens"):
                problems.append(f"{g['gate']}가 {cg['phase']} 프로젝트 종료 뒤인데 재개 기록(reopens)이 없음")
    return problems


def require_test_split(state: dict | None = None) -> None:
    state = state or load_state()
    ts = state.get("test_split", {})
    if not ts.get("allowed"):
        raise PlanError(f"test split 실행이 허가되지 않음(plan/state.json test_split.allowed=false). {ts.get('requires', '')}")


HOLDOUT_PHASES = ("P8", "P12")  # P12: holdout v3 설정마다 1회(P-032)


def require_holdout(config_name: str, out_root: Path, state: dict | None = None) -> None:
    """holdout은 P8에서 설정마다 한 번만(플랜 v2: holdout 1회, E4'·E5). 이미 같은 이름 설정의 holdout 결과가 있으면 거부.
    P620은 읽기 전용이라 대장 대신 결과 폴더(results/*_holdout/summary.json의 name)로 판정한다."""
    state = state or load_state()
    if state.get("current_phase") not in HOLDOUT_PHASES:
        raise PlanError(f"holdout은 {HOLDOUT_PHASES}에서만 실행(현재 {state.get('current_phase')})")
    for s in sorted(Path(out_root).glob("*_holdout/summary.json")):
        if json.loads(s.read_text(encoding="utf-8")).get("name") == config_name:
            raise PlanError(f"'{config_name}' holdout은 이미 실행됨({s.parent.name}) — 다시 돌리지 않는다")


def status_text(state: dict) -> str:
    cur = state["current_phase"]
    p = _phase(state, cur)
    g = entry_gate(state, cur)
    nxt_idx = PHASE_ORDER.index(cur) + 1
    nxt = PHASE_ORDER[nxt_idx] if nxt_idx < len(PHASE_ORDER) else None
    src = state["source_doc"]
    lines = [
        f"[rag-eval-portfolio 기준 상태] plan/state.json (플랜 문서 rev {src['synced_rev']}, 동기화 {src['synced_at']})",
        f"현재 Phase: {cur} {p['name']} ({p['window']})",
        f"진입 근거: {g['gate']} {g['verdict']} {g['date']}, 결정자 {g['decider']}" if g else "진입 근거: 없음. 이 Phase는 아직 시작할 수 없다.",
        "이 Phase의 산출물: " + "; ".join(p["deliverables"]),
        "성공 기준(모두 충족 시 다음 Phase 진입 판정 요청): " + "; ".join(p["success"]),
        "기준 미달 시 대응: " + "; ".join(p["fallback"]),
    ]
    if g and g.get("open"):
        lines.append("남은 조건: " + "; ".join(g["open"]))
    rows = evidence_rows(state, load_evidence(cur))
    met = sum(1 for r in rows if r["met"] is True)
    lines.append(f"성공 기준 증거: {met}/{len(rows)} 충족 (plan/evidence/{cur}.json)"
                 + (" → 모두 충족. make gate-review로 사람에게 판정을 요청한다." if met == len(rows) else ""))
    if nxt:
        lines.append(f"다음 게이트: {nxt} 진입. 사람이 판정해 게이트 기록에 '통과'를 남기기 전에는 {nxt} 작업을 시작하지 않는다.")
    elif (cg := closing_gate(state)):   # I-064
        lines.append(f"다음 게이트: 없음. 프로젝트 종료 판정 {cg['verdict']} {cg['date']}, 결정자 {cg['decider']}")
    else:   # 마지막 Phase(I-057): 다음 Phase가 없어도 게이트 안내는 남긴다
        lines.append("다음 게이트: 없음(마지막 Phase). 성공 기준을 모두 충족하면 make gate-review로 프로젝트 종료 판정을 사람에게 요청한다.")
    lines.append(f"test split 실행 허가: {'예' if state['test_split']['allowed'] else '아니오'}")
    vs = _verify_state()
    lines.append(V.status_line(*vs) if vs else "단위 작업 검증: git을 읽을 수 없어 확인하지 못함")
    lines.append(ISS.status_line(ISS.load()))
    lines.append(REQ.status_line(REQ.load()))
    try:
        from . import checkpoint as CP
        cp = CP.latest()
        since = CP.commits_since_checkpoint()
        lines.append(f"체크포인트: 직전 {cp[0] if cp else '없음'}, 이후 커밋 {len(since)}개"
                     + (" → 검증이 끝났으면 make checkpoint" if since else ""))
    except Exception:
        pass
    lines.append("작업은 위 산출물 중 하나에 해당해야 한다. 해당하지 않으면 시작하기 전에 사람에게 확인한다.")
    lines.append("단위 작업 하나를 커밋하면, 다음 단위 작업 전에 독립된 방법으로 검증하고 plan/verifications.jsonl에 기록한다.")
    lines.append("예상과 다른 실패·틀린 가정·데이터 이상·주장 정정·환경 문제가 생기면 즉시 python -m ragkit.issues new로 기록한다.")
    lines.append("사람의 새 요청은 받는 즉시 python -m ragkit.requests new로 원문과 해석을 남기고, 작업 커밋을 그 요청에 연결한다.")
    return "\n".join(lines)


def render_markdown(state: dict) -> str:
    src = state["source_doc"]
    out = [
        "# 작업 기준 (자동 생성)",
        "",
        f"> 이 파일은 `plan/state.json`에서 `make plan-render`로 생성한다. 직접 고치지 않는다.",
        f"> 원본 플랜 문서: [{src['title']}]({src['url']}) (rev {src['synced_rev']}, 동기화 {src['synced_at']})",
    ]
    if (v2 := state.get("source_doc_v2")):
        out.append(f"> v2 플랜 문서(P5~P8): [{v2['title']}]({v2['url']}) (rev {v2['synced_rev']}, 동기화 {v2['synced_at']})")
    if (v3 := state.get("source_doc_v3")):
        out.append(f"> v3 플랜 문서(P9~P12): [{v3['title']}]({v3['url']}) (rev {v3['synced_rev']}, 동기화 {v3['synced_at']})")
    out += [
        "",
        f"**현재 Phase: {state['current_phase']}** · test split 실행 허가: {'예' if state['test_split']['allowed'] else '아니오'}",
        "",
        "## Phase별 산출물과 판정 기준",
        "",
    ]
    for p in state["phases"]:
        mark = " (현재)" if p["id"] == state["current_phase"] else ""
        out += [f"### {p['id']} {p['name']} ({p['window']}){mark}", "", "**산출물**", ""]
        out += [f"- {d}" for d in p["deliverables"]]
        out += ["", "**성공 기준(모두 충족)**", ""] + [f"- {s}" for s in p["success"]]
        out += ["", "**기준 미달 시 대응**", ""] + [f"- {f}" for f in p["fallback"]] + [""]
    out += ["## 판정 기준값", "", "| Phase | 항목 | 값 |", "| --- | --- | --- |"]
    for ph, items in state["criteria"].items():
        for k, v in items.items():
            out.append(f"| {ph} | `{k}` | {v} |")
    out += ["", "## Phase 게이트 기록", "", "| 게이트 | 날짜 | 판정 | 근거 | 결정자 | 남은 조건 |", "| --- | --- | --- | --- | --- | --- |"]
    for g in state["gates"]:
        name = g["gate"] + (f" (재개: {g['reopens']})" if g.get("reopens") else "")
        out.append(f"| {name} | {g['date']} | {g['verdict']} | {'; '.join(g['evidence'])} | {g['decider']} | {'; '.join(g.get('open', [])) or '-'} |")
    out += ["", f"test split: {state['test_split']['requires']}", ""]
    return "\n".join(out)


def _write_and_verify(new: dict, state_path: str) -> int:
    """state 저장 → PLAN.md 생성 → 정합성 검사. 검사 실패면 원래대로 되돌린다."""
    before = Path(state_path).read_text(encoding="utf-8")
    md_before = PLAN_MD_PATH.read_text(encoding="utf-8") if PLAN_MD_PATH.exists() else None
    save_state(new, state_path)
    PLAN_MD_PATH.write_text(render_markdown(new), encoding="utf-8")
    problems = check(new)
    if problems:
        Path(state_path).write_text(before, encoding="utf-8")
        if md_before is not None:
            PLAN_MD_PATH.write_text(md_before, encoding="utf-8")
        for pr in problems:
            print(f"[실패, 되돌림] {pr}", file=sys.stderr)
        return 1
    return 0


def _commit_guard_hook(git_hook: bool = False) -> int:
    """커밋 직전 검증 규칙 확인.
    - git_hook=False: Claude Code PreToolUse 훅. stdin의 도구 입력이 git commit일 때만 본다. 막으면 exit 2.
    - git_hook=True: git pre-commit 훅(.githooks/pre-commit). 스테이징된 내용으로 판단한다. 막으면 exit 1."""
    if git_hook:
        src = V.source_text_block()   # I-073: 원문 발췌 커밋 차단(검증 상태와 무관하게 항상)
        if src:
            print("[pre-commit] " + src, file=sys.stderr)
            return 1
        if V.PROP_REL in _staged_files():   # R-120: 제안 기록 형식
            import subprocess
            txt = subprocess.run(["git", "show", f":{V.PROP_REL}"], cwd=ROOT, capture_output=True, text=True).stdout
            bad = [p for l in txt.splitlines() if l.strip() for p in V.proposal_problems(json.loads(l))]
            if bad:
                print("[pre-commit] 제안 기록 형식 오류: " + " / ".join(bad), file=sys.stderr)
                return 1
        vs = _guard_state()
        if vs is None:
            return 0
        staged = V.staged_log()
        reason = V.commit_guard(*vs, staged) or _link_block(vs, staged) or _checkpoint_block(vs)
        if reason:
            print("[pre-commit] " + reason, file=sys.stderr)
            return 1
        return 0
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        return 0
    cmd = (payload.get("tool_input") or {}).get("command", "")
    if not re.search(r"\bgit\s+commit\b", cmd):
        return 0
    vs = _guard_state()
    if vs is None:
        return 0
    commits, log = vs
    staged = V.staged_log()
    # 같은 명령 안에서 git add로 검증 기록을 함께 올리는 경우: 작업 트리의 기록을 기준으로 본다
    if staged is None and (V.LOG_REL in cmd or re.search(r"git\s+add\s+(-A|--all|\.)(\s|$)", cmd)):
        staged = V.load_log()
    reason = V.commit_guard(commits, log, staged) or _link_block(vs, staged) or _checkpoint_block(vs)
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


def _proposal_guard_hook() -> int:
    """Claude Code PreToolUse(AskUserQuestion) 훅: 검증된 제안 기록 ID가 없으면 질문을 막는다(exit 2, R-120)."""
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError:
        return 0
    qs = (payload.get("tool_input") or {}).get("questions") or []
    text = json.dumps(qs, ensure_ascii=False)
    reason = V.proposal_guard_text(text, V.load_proposals())
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


def _guard_state() -> tuple[list, list] | None:
    """커밋 판단용 상태: HEAD에 커밋된 검증 기록 기준(작업 트리 아님, I-022)."""
    try:
        log = V.committed_log()
        return V.git_commits(V.baseline(log)), log
    except Exception:
        return None


# 대장류만 고치는 커밋은 체크포인트가 필요한 상태에서도 허용한다(I-024: 연결 보완 커밋까지 막혀 교착).
BOOKKEEPING = {"plan/requests.jsonl", "plan/REQUESTS.md", "plan/issues.jsonl", "plan/ISSUES.md",
               "plan/doc_edits.jsonl", "plan/verifications.jsonl",
               "plan/evidence/api_spend.jsonl", "plan/proposals.jsonl"}   # I-046: 지출 대장(R-050)


def _staged_files() -> set[str]:
    import subprocess
    r = subprocess.run(["git", "diff", "--cached", "--name-only"], cwd=ROOT, capture_output=True, text=True)
    return set(r.stdout.split())


def _index_requests() -> list[dict]:
    """커밋하려는(인덱스의) 요청 대장. 작업 트리가 아니라 실제로 커밋될 내용을 본다(I-022와 같은 이유)."""
    import subprocess
    r = subprocess.run(["git", "show", ":plan/requests.jsonl"], cwd=ROOT, capture_output=True, text=True)
    return [json.loads(l) for l in r.stdout.splitlines() if l.strip()] if r.returncode == 0 else []


def _link_block(vs: tuple, staged: list[dict] | None) -> str | None:
    """검증 커밋이 덮는 단위 작업은 이 커밋 시점에 요청 대장에 연결돼 있어야 한다(I-024 예방)."""
    if staged is None:
        return None
    pending = V.unverified(*vs)
    if not pending:
        return None
    miss = REQ.unlinked([sha for sha, _ in pending], _index_requests())
    if miss:
        return ("검증하는 단위 작업이 요청 대장에 연결되지 않음: " + ", ".join(m[:7] for m in miss)
                + ". python -m ragkit.requests update R-0xx --add-commit <sha> 후 plan/requests.jsonl·REQUESTS.md도 함께 스테이징")
    return None


def _fix_record_staged(vs: tuple, staged: list[dict] | None = None) -> bool:
    """I-058: 이 커밋이 새 '수정 후 통과' 검증 기록(형식 정상, 이슈 대장 연결)을 함께 올리면 True.
    커밋된 코드의 테스트가 깨져 체크포인트를 못 찍을 때, 고치는 커밋까지 막히는 교착을 푼다."""
    if staged is None:
        staged = V.staged_log()
    if not staged:
        return False
    old_ids = {r.get("id") for r in vs[1]}
    known = V._known_issue_ids()
    return any(r.get("id") not in old_ids and r.get("verdict") == "수정 후 통과"
               and not V.record_problems(r, known) for r in staged)


def _checkpoint_block(vs: tuple) -> str | None:
    """사이클(단위 작업→검증)이 끝났는데 체크포인트가 없으면 다음 커밋을 막는다. 대장류만 고치는 커밋은 허용."""
    from . import checkpoint as CP
    staged_files = _staged_files()
    if staged_files and staged_files <= BOOKKEEPING:
        return None
    if _fix_record_staged(vs):   # I-058: 체크포인트를 막는 결함을 고치는 커밋
        return None
    try:
        since = CP.commits_since_checkpoint()
    except Exception:
        return None
    if CP.needs_checkpoint(since, V.unverified(*vs)):
        return (f"직전 체크포인트 이후 커밋 {len(since)}개가 검증까지 끝났는데 체크포인트가 없음. "
                f"make checkpoint를 먼저 실행한다(점검 통과 시 태그 cp-…를 찍음).")
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="기준 문서 기반 진행 관리")
    ap.add_argument("command", choices=["status", "check", "render", "review", "decide", "allow-test", "revoke-test",
                                        "verify-status", "commit-guard", "proposal-check", "proposal-guard"])
    ap.add_argument("--state", default=str(STATE_PATH))
    ap.add_argument("--verdict", choices=VERDICTS)
    ap.add_argument("--decider", default="", help='예: 사용자("통과", 2026-11-28 10:12 채팅)')
    ap.add_argument("--git-hook", action="store_true", help="commit-guard를 git pre-commit 훅으로 실행")
    ap.add_argument("--reason", default="", help="미충족 항목이 있는데 통과할 때, 또는 보류·실패 사유")
    args = ap.parse_args(argv)
    try:
        state = load_state(args.state)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[기준 상태 오류] plan/state.json을 읽을 수 없음: {exc}", file=sys.stderr)
        return 1
    try:
        if args.command == "status":
            print(status_text(state))
            problems = check(state)
            if problems:
                print("[정합성 경고] " + " / ".join(problems))
            return 0
        if args.command == "check":
            problems = check(state)
            md_ok = PLAN_MD_PATH.exists() and PLAN_MD_PATH.read_text(encoding="utf-8") == render_markdown(state)
            if not md_ok:
                problems.append("plan/PLAN.md가 state.json과 다름: make plan-render 필요")
            vs = _verify_state()
            problems += V.check_log(*vs) if vs else ["git을 읽을 수 없어 단위 작업 검증을 확인하지 못함"]
            iss = ISS.load()
            problems += ISS.problems(iss)
            if iss and (not ISS.ISSUES_MD.exists() or ISS.ISSUES_MD.read_text(encoding="utf-8") != ISS.render_markdown(iss)):
                problems.append("plan/ISSUES.md가 issues.jsonl과 다름: make issues-render 필요")
            reqs = REQ.load()
            problems += REQ.problems(reqs)
            if reqs and (not REQ.MD.exists() or REQ.MD.read_text(encoding="utf-8") != REQ.render_markdown(reqs)):
                problems.append("plan/REQUESTS.md가 requests.jsonl과 다름: make requests-render 필요")
            for pr in problems:
                print(f"[실패] {pr}", file=sys.stderr)
            print("기준 상태 정합성: " + ("통과" if not problems else f"문제 {len(problems)}건"))
            return 1 if problems else 0
        if args.command == "render":
            PLAN_MD_PATH.write_text(render_markdown(state), encoding="utf-8")
            print(f"생성: {PLAN_MD_PATH.relative_to(ROOT)}")
            return 0
        if args.command == "review":
            print(review_text(state, load_evidence(state["current_phase"])))
            return 0
        if args.command == "decide":
            if not args.verdict:
                raise PlanError("--verdict 통과|보류|실패 가 필요하다")
            vs = _verify_state()
            if args.verdict == "통과" and (vs is None or V.unverified(*vs)):
                raise PlanError("미검증 단위 작업이 있어 통과를 기록할 수 없다: make verify-status")
            if args.verdict == "통과" and ISS.blocking(ISS.load()):
                raise PlanError("열린 높음 이슈가 있어 통과를 기록할 수 없다: "
                                + ", ".join(i["id"] for i in ISS.blocking(ISS.load())))
            new = decide(state, args.verdict, args.decider, load_evidence(state["current_phase"]), args.reason)
            rc = _write_and_verify(new, args.state)
            if rc == 0:
                g = new["gates"][-1]
                print(f"기록: {g['gate']} {g['verdict']} ({g['date']}) · current_phase={new['current_phase']}")
                print(f"다음: git commit -m \"[{state['current_phase']}] gate: {g['gate']} {g['verdict']}\" 후 플랜 문서 게이트 표에 같은 행 추가")
            return rc
        if args.command == "verify-status":
            vs = _verify_state()
            if vs is None:
                print("git을 읽을 수 없음", file=sys.stderr)
                return 1
            print(V.status_line(*vs))
            for pr in V.check_log(*vs):
                print(f"[실패] {pr}", file=sys.stderr)
            return 1 if V.check_log(*vs) else 0
        if args.command == "commit-guard":
            return _commit_guard_hook(args.git_hook)
        if args.command == "proposal-check":
            bad = [p for r in V.load_proposals() for p in V.proposal_problems(r)]
            for pr in bad:
                print(f"[실패] {pr}", file=sys.stderr)
            print("제안 기록: " + ("통과" if not bad else f"문제 {len(bad)}건"))
            return 1 if bad else 0
        if args.command == "proposal-guard":
            return _proposal_guard_hook()
        if args.command == "revoke-test":
            new = revoke_test(state, args.decider)
            rc = _write_and_verify(new, args.state)
            if rc == 0:
                print("test split 실행 허가를 껐다(승인 기록은 history로).")
            return rc
        new = allow_test(state, args.decider)
        rc = _write_and_verify(new, args.state)
        if rc == 0:
            print("test split 실행 허가 기록 완료. 1회만 실행한다.")
        return rc
    except PlanError as exc:
        print(f"[거부] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
