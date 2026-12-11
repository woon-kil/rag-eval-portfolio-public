"""P12 주기별 결함 주입 1종(P-030): 그날 차례의 결함 하나만 넣어 감시 판정이 잡는지 확인한다.
P620에서 GPU 점검 뒤 실행. 결함 정의·판정은 P11(scripts/p11_faults.py)과 같은 것을 그대로 쓴다.

    PYTHONPATH=src .venv/bin/python scripts/p12_cycle.py --cycle 1 --fault cand100

순서(플랜 P12 산출물, 돌리기 전 고정): 1 cand100 → 2 org_off → 3 slow → 4 cand100.
- cand100: configs/v3_fault_cand100.yaml → 판정 regression이어야 잡힘.
- org_off: /tmp 사본에서 기관 필터를 끔 → regression이어야 잡힘.
- slow: /tmp 사본에서 검색마다 0.15초 → 두 번 연속 평가해 첫 번째는 breach 없음, 두 번째 breach여야 잡힘.
결과는 data/v3/watch/p12_cycle<N>.json(무시 폴더). 원문은 담지 않는다. 저장소는 고치지 않는다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import p11_faults as F  # noqa: E402

ORDER = {1: "cand100", 2: "org_off", 3: "slow", 4: "cand100"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cycle", type=int, required=True)
    ap.add_argument("--fault", choices=["cand100", "org_off", "slow"], required=True)
    a = ap.parse_args()
    if ORDER.get(a.cycle) != a.fault:
        raise SystemExit(f"플랜 순서와 다름: {a.cycle}주기는 {ORDER.get(a.cycle)}")
    st = F.W.load_state()
    base = F.W._rows(F.ROOT / st["baseline_dir"])
    rep = {"cycle": a.cycle, "fault": a.fault, "baseline_dir": st["baseline_dir"], "budget_ms": F.W.LAT_BUDGET_MS,
           "started": dt.datetime.now().isoformat(timespec="seconds"), "cases": {}}
    try:
        if a.fault == "cand100":
            c = F.judged(F.evaluate(F.ROOT, "configs/v3_fault_cand100.yaml"), base, [])
            rep["cases"]["run"] = c
            caught = c["status"] == "regression"
        elif a.fault == "org_off":
            c = F.judged(F.evaluate(F.fault_copy(F.ORG_OFF), F.BASE_CFG), base, [])
            rep["cases"]["run"] = c
            caught = c["status"] == "regression"
        else:
            root, h = F.fault_copy(F.SLOW), []
            r1 = F.judged(F.evaluate(root, F.BASE_CFG), base, h)
            r2 = F.judged(F.evaluate(root, F.BASE_CFG), base, h)
            rep["cases"] = {"run1": r1, "run2": r2}
            caught = (not r1["latency"]["breach"]) and r2["latency"]["breach"]
    finally:
        shutil.rmtree(F.TMP, ignore_errors=True)
    rep["caught"] = caught
    out = F.ROOT / f"data/v3/watch/p12_cycle{a.cycle}.json"
    out.write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0 if caught else 1


if __name__ == "__main__":
    sys.exit(main())
