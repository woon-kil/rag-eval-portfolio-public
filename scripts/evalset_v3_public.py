"""평가셋 v3 공개본 만들기·복원(P12 재현). 방식은 v2와 같다(scripts/evalset_v2_public.py를 경로만 바꿔 씀).

    PYTHONPATH=src .venv/bin/python scripts/evalset_v3_public.py make      # 맥북: 잠긴 평가셋 v3 → 원문을 가린 공개본(커밋)
    PYTHONPATH=src .venv/bin/python scripts/evalset_v3_public.py restore   # 재현: 공개본 + 색인(9c6962076c81) → 복원, 해시 확인

공개 보기 = 잠긴 평가셋 v3(349문항)에서 meta.old_value(v2 문항의 옛 판 원문 조각)만 뺀 것. 평가는 old_value를 쓰지 않는다.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import evalset_v2_public as V  # noqa: E402

V.LOCK = ROOT / "data/evalset/evalset_v3.lock.json"
V.PUB = ROOT / "data/evalset/evalset_v3.public.jsonl"
V.PUB_LOCK = ROOT / "data/evalset/evalset_v3.public.lock.json"
V.RESTORED = ROOT / "data/evalset/evalset_v3.restored.jsonl"     # gitignore(원문 포함)


def main(cmd: str) -> int:
    rc = V.main(cmd)
    if cmd == "make":                                   # 공개 잠금의 버전 이름만 v3로
        d = json.loads(V.PUB_LOCK.read_text(encoding="utf-8"))
        d["version"] = "evalset-v3-public"
        d["how"] = d["how"].replace("evalset_v2_public.py", "evalset_v3_public.py")
        V.PUB_LOCK.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "restore"))
