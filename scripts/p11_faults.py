"""P11 결함 주입: 일부러 나쁜 변경 3종을 넣어 감시 판정이 잡는지, 아무것도 안 바꾸면 경보가 없는지,
되돌리면 기준선 수치로 돌아오는지 확인한다. P620에서 실행(GPU 점검 뒤). 결과는 아래 참고(원문 없음)

    PYTHONPATH=src .venv/bin/python scripts/p11_faults.py

규칙(돌리기 전 고정):
- 기준선: data/v3/watch/state.json의 baseline_dir(감시 기준선과 같음), 설정 configs/exp_v3_e5_org.yaml.
- 같음 ×2: 기준선 설정을 두 번 평가 → 둘 다 판정 ok, 지연 breach 없음이어야 '헛경보 0'.
- ① 나쁜 설정: configs/v3_fault_cand100.yaml → 판정 regression이어야 함.
- ② 코드 결함(기관 필터 꺼짐): /tmp 사본의 orgs.OrgFilterRetriever.search가 기관을 무시 → regression이어야 함.
- ③ 지연 증가: /tmp 사본의 search마다 0.15초 더함 → 두 번 연속 평가해 두 번째에서 지연 breach여야 함.
- 되돌림: ①을 되돌린 상태(= 기준선 설정)로 평가 → 기준선과 문항 순위가 모두 같아야 함(같음 ×2의 두 번째를 씀).
결과는 P620 data/v3/watch/p11_faults.json(무시 폴더)에 쓰고, 맥북에서 plan/evidence/P11_faults.json으로 옮긴다. 저장소(P620, pull 전용)는 고치지 않는다. 코드 결함은 /tmp/p11fault에 src·configs만 복사하고 data·.venv는 링크.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragkit import watch as W  # noqa: E402

TMP = Path("/tmp/p11fault")
BASE_CFG = "configs/exp_v3_e5_org.yaml"
ORG_OFF = ("        if org is not None:\n            keep = self.docs_by_org[norm_org(org)]",
           "        if False:  # P11 결함 주입: 기관 필터 꺼짐\n            keep = self.docs_by_org[norm_org(org)]")
SLOW = ("    def search(self, query: str, k: int, exclude: Sequence[str] = ()) -> list[RetrievedChunk]:\n        org = self.recognize(query)",
        "    def search(self, query: str, k: int, exclude: Sequence[str] = ()) -> list[RetrievedChunk]:\n        import time; time.sleep(0.15)  # P11 결함 주입: 지연 증가\n        org = self.recognize(query)")


def evaluate(root: Path, cfg: str) -> Path:
    r = subprocess.run([str(ROOT / ".venv/bin/python"), "-m", "ragkit.runner", "--config", cfg, "--split", "dev",
                        "--out", str(root / "results")], cwd=root, env={"PYTHONPATH": str(root / "src"), "PATH": "/usr/bin:/bin",
                        "HOME": str(Path.home())}, capture_output=True, text=True)
    line = [l for l in r.stdout.splitlines() if "→" in l]
    if r.returncode != 0 or not line:
        raise SystemExit(f"평가 실패({cfg}): {r.stderr[-400:]}")
    return Path(line[-1].split("→")[-1].strip()) if Path(line[-1].split("→")[-1].strip()).is_absolute() else root / line[-1].split("→")[-1].strip()


def fault_copy(patch: tuple[str, str]) -> Path:
    if TMP.exists():
        shutil.rmtree(TMP)
    TMP.mkdir()
    shutil.copytree(ROOT / "src", TMP / "src")
    shutil.copytree(ROOT / "configs", TMP / "configs")
    (TMP / "data").symlink_to(ROOT / "data")
    (TMP / ".env").symlink_to(ROOT / ".env")      # 색인 DB 접속(값은 읽지도 찍지도 않음, 링크만)
    (TMP / "results").mkdir()
    f = TMP / "src/ragkit/orgs.py"
    s = f.read_text(encoding="utf-8")
    assert s.count(patch[0]) == 1, "결함 주입 위치를 못 찾음"
    f.write_text(s.replace(patch[0], patch[1]), encoding="utf-8")
    return TMP


def judged(out: Path, base: dict, hist: list) -> dict:
    j = W.judge(base, W._rows(out))
    p95 = json.loads((out / "latency.json").read_text(encoding="utf-8")).get("p95_ms")
    lat = W.latency_check(p95, hist)
    hist.append(p95)
    status = "regression" if (j["verdict"] == "regression" or lat["breach"]) else j["verdict"]
    return {"result_dir": out.name, "status": status, "lost_hit5": j.get("lost_hit5"), "other_org_new": len(j.get("other_org_new") or []),
            "certain_drops": j.get("certain_drops"), "rr10_changed": j.get("rr10_changed"), "latency": lat}


def main() -> int:
    st = W.load_state()
    base = W._rows(ROOT / st["baseline_dir"])
    rep = {"baseline_dir": st["baseline_dir"], "budget_ms": W.LAT_BUDGET_MS, "cases": {}}
    hist: list = []
    rep["cases"]["same_1"] = judged(evaluate(ROOT, BASE_CFG), base, hist)
    rep["cases"]["same_2_and_revert"] = judged(evaluate(ROOT, BASE_CFG), base, hist)
    rep["cases"]["fault1_bad_config_cand100"] = judged(evaluate(ROOT, "configs/v3_fault_cand100.yaml"), base, list(hist))
    rep["cases"]["fault2_org_filter_off"] = judged(evaluate(fault_copy(ORG_OFF), BASE_CFG), base, list(hist))
    slow_root = fault_copy(SLOW)
    h3 = list(hist)
    rep["cases"]["fault3_latency_run1"] = judged(evaluate(slow_root, BASE_CFG), base, h3)
    rep["cases"]["fault3_latency_run2"] = judged(evaluate(slow_root, BASE_CFG), base, h3)
    shutil.rmtree(TMP, ignore_errors=True)
    c = rep["cases"]
    rep["pass"] = {
        "no_false_alarm_twice": c["same_1"]["status"] == "ok" and c["same_2_and_revert"]["status"] == "ok",
        "catch_bad_config": c["fault1_bad_config_cand100"]["status"] == "regression",
        "catch_org_filter_off": c["fault2_org_filter_off"]["status"] == "regression",
        "catch_latency_on_second": (not c["fault3_latency_run1"]["latency"]["breach"]) and c["fault3_latency_run2"]["latency"]["breach"],
        "revert_returns_to_baseline": c["same_2_and_revert"]["rr10_changed"] == 0,
    }
    out = ROOT / "data/v3/watch/p11_faults.json"
    out.write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=1))
    return 0 if all(rep["pass"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
