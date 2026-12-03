"""두 실행 결과 비교와 CI 게이트: `python -m ragkit.compare results/A results/B`

- 같은 평가셋(evalset_sha)·같은 split끼리만 비교한다.
- 질문별 hit@5 차이(B - A)의 쌍대 부트스트랩 95% 신뢰구간을 보고한다.
- 신뢰구간 상한이 0 미만(확실한 하락)이면 종료 코드 1을 돌려 CI를 실패시킨다.
  실패 후 되돌릴지, 사유를 PR에 남기고 수용할지는 사람이 결정한다.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .metrics import CI, paired_bootstrap_ci


def _load(run_dir: Path) -> tuple[dict, dict[str, dict]]:
    summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    records = {}
    for line in (run_dir / "retrieval.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            records[r["q_id"]] = r
    return summary, records


def compare(dir_a: str | Path, dir_b: str | Path, metric: str = "hit@5", seed: int = 0) -> CI:
    sa, ra = _load(Path(dir_a))
    sb, rb = _load(Path(dir_b))
    if sa["evalset_sha"] != sb["evalset_sha"]:
        raise ValueError(f"평가셋이 다름({sa['evalset_sha']} vs {sb['evalset_sha']}): 비교 불가")
    if sa["split"] != sb["split"]:
        raise ValueError("split이 다름: 비교 불가")
    common = sorted(set(ra) & set(rb))
    if len(common) != len(ra) or len(common) != len(rb):
        raise ValueError("두 실행의 질문 집합이 다름")
    return paired_bootstrap_ci([ra[q][metric] for q in common], [rb[q][metric] for q in common], seed=seed)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="두 실행 비교(쌍대 부트스트랩)")
    p.add_argument("baseline")
    p.add_argument("candidate")
    p.add_argument("--metric", default="hit@5")
    args = p.parse_args(argv)
    ci = compare(args.baseline, args.candidate, args.metric)
    verdict = "개선" if ci.low > 0 else ("하락" if ci.high < 0 else "차이 없음")
    print(f"{args.metric} Δ={ci.mean:+.4f} 95% CI [{ci.low:+.4f}, {ci.high:+.4f}] → {verdict}")
    return 1 if ci.high < 0 else 0


if __name__ == "__main__":
    sys.exit(main())
