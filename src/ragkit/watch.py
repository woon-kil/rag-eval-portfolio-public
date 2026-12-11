"""v3 회귀 감시 무인 실행(P9, P-022).

    PYTHONPATH=src .venv/bin/python -m ragkit.watch run [--config configs/exp_v2f_e5_org.yaml] [--force]
    PYTHONPATH=src .venv/bin/python -m ragkit.watch set-baseline <results/<run>_dev>   # 사람 승인 뒤에만

한 번 실행 = 사전 점검 → (새 커밋이 있을 때만) dev 평가 → 기준선과 짝지은 비교 → JSON 보고 → 알림 → 종료 코드.

종료 코드: 0 나빠짐 없음 · 1 주의/확실한 하락 · 2 오류 · 3 미룸(다른 프로젝트가 GPU·Ollama 사용 중) · 4 변경 없음(건너뜀)

판정(플랜 P11, P-022 2차 검증):
① 문항 단위: 기준선에서 맞던(상위 5) 문항이 틀리거나 다른 기관 청크가 새로 생기면 '주의' + 문항 목록.
   같은 코드·설정이면 결과가 바이트 단위로 같으므로(V208·P9 g_base) 바뀐 문항은 모두 실제 변화다.
② 합계: 유형별 Recall@5·MRR@10 차이의 짝지은 묶음 95% 상한 < 0 → '확실한 하락'.
지연(③)은 P11에서 붙인다.

상태·보고는 data/v3/watch/(커밋 안 함). 기준선은 사람이 정한다(set-baseline). 알림은 환경 변수
WATCH_WEBHOOK_URL(Mattermost 수신 웹훅)이 있으면 보내고, 없으면 보고 파일만 남긴다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WATCH_DIR = ROOT / "data" / "v3" / "watch"
DEFAULT_CONFIG = "configs/exp_v2f_e5_org.yaml"
KINDS = {"onehop": ("fact", "table"), "twohop": ("twohop",), "revision": ("revision",)}
EXIT = {"ok": 0, "regression": 1, "error": 2, "deferred": 3, "unchanged": 4}
LAT_BUDGET_MS = 500          # 검색+리랭크 p95 예산(플랜 P11 ③): 2회 연속 넘으면 '지연 초과'
CAUSE_PATHS = ["src", "configs", "data/manifests"]   # 원인 후보로 볼 변경(코드·설정·코퍼스 목록)
CHANGE_LOG_DIR = ROOT / "data" / "v2" / "change_log"  # 주 1회 문서 개정 감지(v2_change_detect, 메타데이터만)


# ---------- 사전 점검 ----------

def other_gpu_users(apps_csv: str, cmdline_of) -> list[str]:
    """nvidia-smi compute-apps 출력에서 이 프로젝트 데모가 아닌 GPU 프로세스. cmdline_of(pid) -> str."""
    out = []
    for line in apps_csv.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if not parts or not parts[0].isdigit():
            continue
        cmd = cmdline_of(int(parts[0])) or ""
        if "ragkit.demo" in cmd or "ragkit.watch" in cmd or "ragkit.runner" in cmd and str(ROOT) in cmd:
            continue
        out.append(f"pid {parts[0]} {parts[1] if len(parts) > 1 else ''} {cmd[:60]}".strip())
    return out


def recent_llm_requests(ollama_log: str) -> int:
    return len(re.findall(r'"/api/(?:chat|generate|embed)"', ollama_log))


def precheck(run=subprocess.run) -> dict:
    """다른 프로젝트 사용 여부. 실패한 확인은 '알 수 없음'으로 남기고 미루지는 않는다."""
    def cmdline(pid: int) -> str:
        try:
            return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            return ""
    res = {"gpu_others": None, "llm_requests_10m": None}
    try:
        r = run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader"],
                capture_output=True, text=True, timeout=20)
        res["gpu_others"] = other_gpu_users(r.stdout, cmdline) if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        r = run(["docker", "logs", "--since", "10m", "ollama"], capture_output=True, text=True, timeout=30)
        res["llm_requests_10m"] = recent_llm_requests(r.stdout + r.stderr) if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        pass
    res["busy"] = bool(res["gpu_others"]) or bool(res["llm_requests_10m"])
    return res


# ---------- 판정 ----------

def _rows(d: Path) -> dict:
    return {r["q_id"]: r for r in map(json.loads, (d / "retrieval.jsonl").open(encoding="utf-8"))}


def _paired_upper(diff: list[float], groups: list[str], n: int = 2000, seed: int = 0) -> float:
    import numpy as np
    gs = sorted(set(groups))
    idx = {g: [i for i, x in enumerate(groups) if x == g] for g in gs}
    d = np.array(diff)
    rng = np.random.default_rng(seed)
    bs = [float(d[[i for g in rng.choice(gs, len(gs)) for i in idx[g]]].mean()) for _ in range(n)]
    return float(np.percentile(bs, 97.5))


def judge(base: dict, new: dict) -> dict:
    """base·new: q_id → retrieval 행. 문항 단위 주의와 합계 확실한 하락."""
    if set(base) != set(new):
        return {"verdict": "error", "reason": "기준선과 문항이 다름(평가셋이 바뀜?)"}
    q = sorted(k for k in base if base[k].get("hit@5") is not None)
    lost = [k for k in q if base[k]["hit@5"] == 1 and new[k]["hit@5"] == 0]
    gained = [k for k in q if base[k]["hit@5"] == 0 and new[k]["hit@5"] == 1]
    other_org = [k for k in q if (new[k].get("other_org_top5") or 0) > (base[k].get("other_org_top5") or 0)]
    groups = [base[k].get("group") or k for k in q]
    drops = []
    for name, types in [("전체", None), *KINDS.items()]:
        sel = [i for i, k in enumerate(q) if types is None or base[k]["qtype"] in types]
        if not sel:
            continue
        for metric in ("hit@5", "rr@10"):
            diff = [new[q[i]][metric] - base[q[i]][metric] for i in sel]
            if any(diff) and _paired_upper(diff, [groups[i] for i in sel]) < 0:
                drops.append(f"{name} {metric} 평균 {sum(diff) / len(diff):+.4f}")
    changed = [k for k in q if new[k]["rr@10"] != base[k]["rr@10"]]
    verdict = "regression" if (lost or other_org or drops) else "ok"
    return {"verdict": verdict, "n": len(q), "lost_hit5": lost, "gained_hit5": gained,
            "other_org_new": other_org, "certain_drops": drops, "rr10_changed": len(changed)}


# ---------- 상태·알림 ----------

def load_state() -> dict:
    f = WATCH_DIR / "state.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def save_state(s: dict) -> None:
    WATCH_DIR.mkdir(parents=True, exist_ok=True)
    (WATCH_DIR / "state.json").write_text(json.dumps(s, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def notify(text: str, url: str | None = None) -> str:
    url = url or os.environ.get("WATCH_WEBHOOK_URL")
    if not url:
        return "알림 주소 없음(보고 파일만)"
    try:
        req = urllib.request.Request(url, data=json.dumps({"text": text}, ensure_ascii=False).encode(),
                                     headers={"Content-Type": "application/json",
                                              # Cloudflare가 기본 Python-urllib 이름을 막음(403, error 1010, I-089)
                                              "User-Agent": "rag-eval-watch/1.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return f"보냄({r.status})"
    except Exception as exc:   # 알림 실패가 감시를 멈추게 하지 않는다(주소는 남기지 않음)
        return f"알림 실패: {type(exc).__name__} {getattr(exc, 'code', '')}".strip()


def summary_line(rep: dict) -> str:
    v = rep["status"]
    j = rep.get("judge") or {}
    lat_only = (rep.get("latency") or {}).get("breach") and not (j.get("lost_hit5") or j.get("other_org_new") or j.get("certain_drops"))
    head = {"ok": "✅ 나빠짐 없음", "regression": "⏱ 지연 초과" if lat_only else ("⛔ 확실한 하락" if j.get("certain_drops") else "⚠️ 주의(문항 단위)"),
            "deferred": "⏸ 미룸", "error": "❌ 오류", "unchanged": "– 변경 없음"}[v]
    bits = [f"[rag-eval v3 감시] {head}", f"커밋 {rep.get('commit')}"]
    if j.get("lost_hit5"):
        bits.append(f"맞던 문항이 틀림 {len(j['lost_hit5'])}개: {', '.join(j['lost_hit5'][:8])}")
    if j.get("gained_hit5"):
        bits.append(f"새로 맞은 문항 {len(j['gained_hit5'])}개")
    if j.get("other_org_new"):
        bits.append(f"다른 기관 청크 새로 생김 {len(j['other_org_new'])}개")
    if j.get("certain_drops"):
        bits.append("확실한 하락: " + "; ".join(j["certain_drops"]))
    lat = rep.get("latency") or {}
    if lat.get("breach"):
        bits.append(f"⏱ 지연 초과: 검색 p95 {lat['p95_ms']}ms > {lat['budget_ms']}ms (2회 연속)")
    elif lat.get("over"):
        bits.append(f"⏱ 지연 예산 넘음 1회: p95 {lat['p95_ms']}ms (다음에도 넘으면 경보)")
    if rep.get("reason"):
        bits.append(rep["reason"])
    if rep.get("suggestion"):
        bits.append("제안: " + rep["suggestion"])
    dc = rep.get("doc_changes")
    if dc and dc.get("n"):
        bits.append(f"📄 문서 개정 {dc['n']}건 감지({dc['date']}): {', '.join(dc['titles'])} — 측정 코퍼스는 v3 동안 고정, 반영은 사람 승인 뒤 별도 버전 작업")
    if dc and dc.get("errors"):
        bits.append(f"📄 개정 감지 오류 {dc['errors']}건({dc['date']}) — data/v2/change_log 확인")
    if rep.get("demo_restart_needed"):
        bits.append("데모가 옛 코드로 떠 있음: GPU 확인 뒤 systemctl --user restart rag-demo")
    return " · ".join(bits)


def demo_restart_needed(url: str = "http://127.0.0.1:8770/api/health"):
    """데모가 옛 코드로 떠 있으면 True, 확인 못 하면 None(데모가 꺼져 있어도 감시는 계속)."""
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return bool(json.load(r).get("restart_needed"))
    except Exception:
        return None


def latency_check(p95: float | None, history: list) -> dict:
    """history: 이전 실행들의 p95(최근이 끝). 이번과 직전이 모두 예산을 넘으면 breach."""
    if p95 is None:
        return {"p95_ms": None, "breach": False, "over": False}
    over = p95 > LAT_BUDGET_MS
    prev_over = bool(history) and history[-1] is not None and history[-1] > LAT_BUDGET_MS
    return {"p95_ms": p95, "budget_ms": LAT_BUDGET_MS, "over": over, "breach": over and prev_over}


def cause_candidates(since: str | None, head: str, run=subprocess.run) -> list[str]:
    """마지막으로 나빠짐 없던 커밋 이후 코드·설정·코퍼스 목록을 바꾼 커밋(새 것 먼저)."""
    if not since or since == head:
        return []
    r = run(["git", "log", "--format=%h %s", f"{since}..{head}", "--", *CAUSE_PATHS], cwd=ROOT,
            capture_output=True, text=True)
    return [l for l in r.stdout.splitlines() if l.strip()][:10] if r.returncode == 0 else []


def suggestion(rep: dict) -> str:
    """사람에게 내밀 다음 행동. 실행은 하지 않는다(되돌리기·기준선 갱신은 사람 승인)."""
    if rep["status"] == "regression":
        c = rep.get("causes") or []
        if not c:
            return "원인 후보 커밋 없음(설정·환경 변화 가능) — 결과 폴더와 기준선을 비교해 확인"
        first = c[0].split()[0]
        return f"원인 후보 {len(c)}개(새 것 먼저). 가장 최근 후보 되돌리기 제안: git revert {first} → PR, 다음 감시에서 기준선 수치로 돌아오는지 확인"
    if rep["status"] == "ok" and rep.get("commit") != rep.get("baseline_commit"):
        j = rep.get("judge") or {}
        if not j.get("rr10_changed") and not j.get("gained_hit5"):
            return ""        # 기준선과 순위가 모두 같으면 갱신할 것이 없다(헛제안 방지)
        return f"나빠짐 없이 순위가 바뀐 문항 {j.get('rr10_changed', 0)}개 — 기준선 갱신 제안(사람 승인): watch set-baseline {rep.get('result_dir')} --config {rep.get('config')}"
    return ""


def doc_change_notice(st: dict, log_dir: Path | None = None) -> dict | None:
    """아직 알리지 않은 가장 새 개정 감지 결과. 개정·오류가 있으면 알림 거리, 없으면 None(조용히 '봤음'만 기록).
    측정 코퍼스는 v3 동안 고정이므로 반영하지 않고 알리기만 한다(새 판 반영은 사람이 승인한 별도 버전 작업)."""
    log_dir = log_dir or CHANGE_LOG_DIR
    logs = sorted(p for p in log_dir.glob("????-??-??.json")) if log_dir.exists() else []
    if not logs or logs[-1].name == st.get("last_change_log"):
        return None
    st["last_change_log"] = logs[-1].name
    try:
        d = json.loads(logs[-1].read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"date": logs[-1].stem, "n": 0, "titles": [], "errors": 1, "error": type(exc).__name__}
    ch, er = d.get("changed") or [], d.get("errors") or []
    if not ch and not er:
        return None
    return {"date": d.get("date", logs[-1].stem), "checked": d.get("checked"), "n": len(ch),
            "titles": [change_label(c) for c in ch][:5], "errors": len(er)}


def change_label(c: dict) -> str:
    """알림 한 줄: 규정 이름 + 새 판의 시행일·종류. 목록 제목에는 옛 판의 [시행 …]이 붙어 있고 잘려 있어 쓰지 않는다(I-096)."""
    name = re.sub(r"^\d+\.\s*", "", c.get("title") or c.get("seq", "?"))
    name = name.split(" [", 1)[0].strip() or c.get("seq", "?")
    nv = [v for v in (c.get("new_versions") or []) if v.get("eff")]
    if not nv:
        return name
    v = nv[-1] if len(nv) == 1 else max(nv, key=lambda x: x.get("seq", ""))
    more = f" 외 {len(nv) - 1}판" if len(nv) > 1 else ""
    return f"{name} → 새 판 시행 {v['eff']}" + (f" {v['kind']}" if v.get("kind") else "") + more


def git_head() -> str:
    return subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()


# ---------- 실행 ----------

def run_once(config: str | None = None, force: bool = False, pre=precheck, evaluate=None,
             now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now()
    st = load_state()
    config = config or st.get("config") or DEFAULT_CONFIG    # 기준선과 같은 설정으로 잰다(P10 감시 전환)
    rep = {"time": now.isoformat(timespec="seconds"), "commit": git_head(), "config": config}
    base_dir = st.get("baseline_dir")
    if not base_dir:
        return {**rep, "status": "error", "reason": "기준선이 없음: set-baseline으로 사람이 먼저 정함"}
    if not force and st.get("last_checked_commit") == rep["commit"]:
        return {**rep, "status": "unchanged", "reason": "지난 실행 뒤 새 커밋 없음"}
    pc = pre()
    rep["precheck"] = pc
    if pc.get("busy"):
        return {**rep, "status": "deferred", "reason": "GPU 또는 Ollama를 쓰는 중(다른 프로젝트나 우리 데모의 생성 요청) — 다음 실행 때 다시"}
    if evaluate is None:
        from .runner import run as evaluate_run
        evaluate = lambda c: evaluate_run(ROOT / c, "dev", ROOT / "results")
    try:
        out = Path(evaluate(config))
        j = judge(_rows(ROOT / base_dir if not Path(base_dir).is_absolute() else Path(base_dir)), _rows(out))
    except Exception as exc:
        return {**rep, "status": "error", "reason": f"{type(exc).__name__}: {str(exc)[:200]}"}
    rep.update({"result_dir": str(out.relative_to(ROOT)) if out.is_relative_to(ROOT) else str(out),
                "baseline_dir": base_dir, "baseline_commit": st.get("baseline_commit"), "judge": j, "status": j["verdict"]})
    lf = out / "latency.json"
    p95 = json.loads(lf.read_text(encoding="utf-8")).get("p95_ms") if lf.exists() else None
    lat = latency_check(p95, st.get("latency_history", []))
    rep["latency"] = lat
    if lat["breach"] and rep["status"] == "ok":
        rep["status"] = "regression"
    st["latency_history"] = (st.get("latency_history", []) + [p95])[-10:]
    if rep["status"] == "regression":
        rep["causes"] = cause_candidates(st.get("last_ok_commit") or st.get("baseline_commit"), rep["commit"])
    elif rep["status"] == "ok":
        st["last_ok_commit"] = rep["commit"]
    rep["suggestion"] = suggestion(rep)
    st["last_checked_commit"] = rep["commit"]
    save_state(st)
    return rep


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="v3 회귀 감시")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--config", default=None, help="생략하면 기준선을 정할 때의 설정")
    r.add_argument("--force", action="store_true", help="새 커밋이 없어도 평가")
    b = sub.add_parser("set-baseline")
    b.add_argument("result_dir")
    b.add_argument("--by", required=True, help='승인한 사람과 말, 예: 사용자("승인", 2026-12-05)')
    b.add_argument("--config", default=DEFAULT_CONFIG, help="이 기준선을 만든 설정(이후 감시가 같은 설정으로 잼)")
    j = sub.add_parser("judge", help="두 결과 폴더를 감시 판정 규칙으로 비교(재현용, 상태 파일을 건드리지 않음)")
    j.add_argument("base")
    j.add_argument("new")
    a = ap.parse_args(argv)
    if a.cmd == "judge":
        res = judge(_rows(Path(a.base)), _rows(Path(a.new)))
        print(json.dumps({k: res.get(k) for k in ("verdict", "n", "lost_hit5", "other_org_new", "certain_drops", "rr10_changed")},
                         ensure_ascii=False, default=str))
        return 1 if res["verdict"] == "regression" else 0
    WATCH_DIR.mkdir(parents=True, exist_ok=True)
    if a.cmd == "set-baseline":
        d = Path(a.result_dir)
        if not (ROOT / d / "retrieval.jsonl").exists() and not (d / "retrieval.jsonl").exists():
            print(f"[거부] 결과 폴더가 아님: {d}", file=sys.stderr)
            return 2
        st = load_state()
        if st.get("baseline_dir"):
            st.setdefault("baseline_history", []).append({k: st[k] for k in ("baseline_dir", "baseline_by", "baseline_at", "config") if k in st})
        st.update({"baseline_dir": str(d), "baseline_by": a.by, "baseline_at": dt.date.today().isoformat(), "config": a.config,
                   "baseline_commit": git_head()})
        st["last_ok_commit"] = st["baseline_commit"]
        st.pop("last_checked_commit", None)      # 새 기준선은 다음 실행에서 바로 잰다
        save_state(st)
        print(f"기준선: {d} ({a.by})")
        return 0
    with open(WATCH_DIR / ".lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("[미룸] 다른 감시 실행이 진행 중", file=sys.stderr)
            return EXIT["deferred"]
        rep = run_once(a.config, a.force)
        st = load_state()
        rep["doc_changes"] = doc_change_notice(st)
        save_state(st)
    rep["demo_restart_needed"] = demo_restart_needed()
    line = summary_line(rep)
    send = rep["status"] != "unchanged" or bool(rep["doc_changes"])   # 커밋이 없어도 문서 개정은 알림
    rep["notify"] = notify(line) if send else "보내지 않음(변경 없음)"
    (WATCH_DIR / "reports").mkdir(parents=True, exist_ok=True)
    f = WATCH_DIR / "reports" / f"{rep['time'].replace(':', '')}.json"
    f.write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(line)
    return EXIT[rep["status"]]


if __name__ == "__main__":
    sys.exit(main())
