"""P11 되돌리기 흐름 확인: 나쁜 커밋 → 감시가 원인 커밋과 'git revert' 제안 → 제안대로 되돌림 → 기준선 수치로 돌아옴.
P620에서 실행(GPU 점검 뒤). 실제 저장소·감시 상태·알림은 건드리지 않는다.

    PYTHONPATH=src .venv/bin/python scripts/p11_revert_flow.py

규칙(돌리기 전 고정):
- /tmp/p11rev에 이 저장소를 HEAD로 복제(git clone, 로컬). 커밋되지 않는 큰 폴더(data/index, data/v2/work, data/v3/work)와
  .env만 원본으로 링크. 감시 상태 폴더(data/v3/watch)는 복제본 자체 것이라 실제 감시와 섞이지 않는다.
- 기준선: 실제 감시 기준선 결과 폴더를 복제본 results/로 복사, 설정 configs/exp_v3_e5_org.yaml, 기준 커밋 = 복제 HEAD.
- 나쁜 커밋: configs/exp_v2f_e5_org.yaml(감시 설정이 이어받는 기본 설정)에 벡터·BM25 후보 100을 넣어 커밋.
  (P9 격자·P11 결함 주입에서 문항 단위로 나빠짐이 확인된 변경)
- 감시 1회(run_once, 알림 없음) → regression이고 원인 후보 맨 앞이 그 커밋, 제안에 'git revert <그 커밋>'이 있어야 함.
- 제안 문장에서 커밋을 읽어 그대로 git revert --no-edit → 감시 1회 → ok, 기준선 대비 순위 바뀐 문항 0이어야 함.
결과: 원본 data/v3/watch/p11_revert_flow.json(무시 폴더). 복제본은 끝나고 지운다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1]
TMP = Path("/tmp/p11rev")
BAD = "  vector: {candidates: 100}\n  bm25: {candidates: 100}\n"
GIT_ID = ["-c", "user.name=p11-revert-test", "-c", "user.email=p11-revert-test@localhost"]   # 복제본 커밋에만, 설정 파일은 안 바꿈


def sh(*cmd, cwd=TMP) -> str:
    r = subprocess.run(list(cmd), cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"실패: {' '.join(cmd)}\n{r.stderr[-400:]}")
    return r.stdout.strip()


def watch_once():
    """복제본의 ragkit.watch로 한 번 판정(알림 없음). 복제본 코드·설정·상태를 쓴다."""
    code = ("import json,sys; from ragkit import watch as W; "
            "rep=W.run_once(force=True); print(json.dumps(rep, ensure_ascii=False))")
    env = {**os.environ, "PYTHONPATH": str(TMP / "src"), "WATCH_WEBHOOK_URL": ""}
    r = subprocess.run([str(SRC / ".venv/bin/python"), "-c", code], cwd=TMP, env=env, capture_output=True, text=True)
    line = [l for l in r.stdout.splitlines() if l.startswith("{")]
    if r.returncode != 0 or not line:
        raise SystemExit(f"감시 실패: {r.stderr[-600:]}")
    return json.loads(line[-1])


def main() -> int:
    real = json.loads((SRC / "data/v3/watch/state.json").read_text(encoding="utf-8"))
    base_dir = real["baseline_dir"]
    if TMP.exists():
        shutil.rmtree(TMP)
    sh("git", "clone", "-q", str(SRC), str(TMP), cwd="/tmp")
    for d in ("data/index", "data/v2/work", "data/v3/work"):
        (TMP / d).parent.mkdir(parents=True, exist_ok=True)
        if (TMP / d).exists():
            shutil.rmtree(TMP / d)
        (TMP / d).symlink_to(SRC / d)
    (TMP / ".env").symlink_to(SRC / ".env")
    (TMP / "results").mkdir(exist_ok=True)
    shutil.copytree(SRC / base_dir, TMP / base_dir)
    head0 = sh("git", "rev-parse", "--short=12", "HEAD")
    (TMP / "data/v3/watch").mkdir(parents=True, exist_ok=True)
    (TMP / "data/v3/watch/state.json").write_text(json.dumps({
        "baseline_dir": base_dir, "config": "configs/exp_v3_e5_org.yaml", "baseline_commit": head0,
        "last_ok_commit": head0}, ensure_ascii=False), encoding="utf-8")

    # 1) 나쁜 커밋
    cfg = TMP / "configs/exp_v2f_e5_org.yaml"
    s = cfg.read_text(encoding="utf-8")
    assert "retrieval:\n" in s and "candidates" not in s, "기본 설정 모양이 예상과 다름"
    cfg.write_text(s.replace("retrieval:\n", "retrieval:\n" + BAD, 1), encoding="utf-8")
    sh("git", *GIT_ID, "commit", "-q", "-am", "[시험] 검색 후보를 100으로 늘림")
    bad = sh("git", "rev-parse", "--short=12", "HEAD")

    rep1 = watch_once()
    m = re.search(r"git revert (\w+)", rep1.get("suggestion") or "")
    # 2) 감시가 제안한 커밋을 그대로 되돌림
    if m:
        sh("git", *GIT_ID, "revert", "--no-edit", m.group(1))
    rep2 = watch_once()
    out = {
        "baseline_dir": base_dir, "head0": head0, "bad_commit": bad,
        "after_bad": {k: rep1.get(k) for k in ("status", "commit", "causes", "suggestion")} |
                     {"lost_hit5": (rep1.get("judge") or {}).get("lost_hit5"), "rr10_changed": (rep1.get("judge") or {}).get("rr10_changed")},
        "reverted": m.group(1) if m else None,
        "after_revert": {k: rep2.get(k) for k in ("status", "commit", "suggestion")} |
                        {"rr10_changed": (rep2.get("judge") or {}).get("rr10_changed"), "lost_hit5": (rep2.get("judge") or {}).get("lost_hit5")},
    }
    out["pass"] = {
        "caught": rep1.get("status") == "regression",
        "cause_first_is_bad_commit": bool(rep1.get("causes")) and rep1["causes"][0].startswith(bad[:7]),
        "suggests_revert_of_bad": bool(m) and bad.startswith(m.group(1)[:7]),
        "back_to_baseline": rep2.get("status") == "ok" and (rep2.get("judge") or {}).get("rr10_changed") == 0,
    }
    shutil.rmtree(TMP, ignore_errors=True)
    f = SRC / "data/v3/watch/p11_revert_flow.json"
    f.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0 if all(out["pass"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
