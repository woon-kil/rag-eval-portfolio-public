"""실행 환경 점검: 테스트·파싱·검증에 필요한 모듈과 명령이 이 Python 환경에 있는지 확인한다.

I-018(테스트가 /tmp 임시 venv에 의존)에서 나왔다. `make install` 끝에 자동으로 돌고, `make doctor`로 언제든 확인한다.
필수 항목이 빠지면 exit 1. 기기 간 차이를 비교할 수 있게 버전을 함께 출력한다.
"""

from __future__ import annotations

import importlib
import importlib.metadata as md
import importlib.util
import shutil
import sys
from pathlib import Path

REQUIRED_MODULES = {          # 모듈: 배포 패키지 이름
    "yaml": "PyYAML", "numpy": "numpy", "rapidfuzz": "rapidfuzz", "apted": "apted",
    "pytest": "pytest", "pymupdf": "PyMuPDF", "hwp5": "pyhwp", "olefile": "olefile",
}
REQUIRED_COMMANDS = ("hwp5html", "hwp5txt")
# 존재만 보면 놓친다(I-020: pyhwp가 선언하지 않은 six가 없어 hwp5html이 실행 시 실패). 실제 변환 경로가 쓰는 모듈을 import한다.
FUNCTIONAL_IMPORTS = ("hwp5.dataio", "hwp5.xmlmodel", "hwp5.hwp5html", "pymupdf", "olefile", "apted", "rapidfuzz.fuzz")
OPTIONAL_MODULES = {"psycopg": "psycopg", "sentence_transformers": "sentence-transformers",
                    "kiwipiepy": "kiwipiepy", "openai": "openai"}


def find_command(name: str) -> str | None:
    """현재 Python 환경의 bin을 먼저 보고, 없으면 PATH. 파서도 같은 규칙을 쓴다."""
    local = Path(sys.executable).parent / name
    return str(local) if local.exists() else shutil.which(name)


def _version(dist: str) -> str:
    try:
        return md.version(dist)
    except md.PackageNotFoundError:
        return "?"


EXPECTED_PY = (3, 12)   # Makefile PYVER와 맞춘다


def main() -> int:
    print(f"python {sys.version.split()[0]} ({sys.executable})")
    missing = []
    if sys.version_info[:2] != EXPECTED_PY:
        print(f"  경고 Python {sys.version_info[0]}.{sys.version_info[1]} (기준 {EXPECTED_PY[0]}.{EXPECTED_PY[1]}). "
              f"결과가 다를 수 있으니 make install로 다시 만든다")
    for mod, dist in REQUIRED_MODULES.items():
        ok = importlib.util.find_spec(mod) is not None
        print(f"  {'OK ' if ok else '없음'} {mod:22} {_version(dist) if ok else ''}")
        if not ok:
            missing.append(mod)
    for mod in FUNCTIONAL_IMPORTS:
        try:
            importlib.import_module(mod)
            print(f"  OK  import {mod}")
        except Exception as exc:   # 하위 의존성 누락까지 잡는다
            print(f"  실패 import {mod}: {type(exc).__name__}: {exc}")
            missing.append(f"import {mod}")
    for cmd in REQUIRED_COMMANDS:
        path = find_command(cmd)
        print(f"  {'OK ' if path else '없음'} {cmd:22} {path or ''}")
        if not path:
            missing.append(cmd)
    for mod, dist in OPTIONAL_MODULES.items():
        ok = importlib.util.find_spec(mod) is not None
        print(f"  {'OK ' if ok else '-  '} {mod:22} {_version(dist) if ok else '(선택: P620 측정용)'}")
    if missing:
        print(f"빠진 필수 항목: {', '.join(missing)} → make install", file=sys.stderr)
        return 1
    print("환경 점검: 통과")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
