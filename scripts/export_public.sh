#!/usr/bin/env bash
# 공개용 새 저장소 사본 만들기(I-073, R-165). 지금 저장소의 이력(원문 발췌가 남은 과거 커밋)은 가져가지 않는다.
#
#   scripts/export_public.sh <출력 폴더> <새 저장소 owner/name>
#
# 1) HEAD 파일만 꺼낸다(git archive: 추적 파일만, gitignore된 원문·색인·평가셋 원본은 빠짐)
# 2) README의 clone 주소를 새 저장소로 바꾼다
# 3) 원문 30자 일치 검사(훅과 같은 방식, 허용 목록 없이)로 모든 파일을 훑어 1건이라도 있으면 멈춘다
# 4) 새 git 이력 1커밋을 만든다(원격 생성·push는 이 스크립트 밖에서, 사람 승인 뒤)
set -euo pipefail
OUT=${1:?출력 폴더}
REPO=${2:?새 저장소 owner/name}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
PY="$ROOT/.venv/bin/python"

[ -e "$OUT" ] && { echo "이미 있음: $OUT" >&2; exit 1; }
[ -z "$(git -C "$ROOT" status --porcelain --untracked-files=no)" ] || { echo "커밋 안 된 변경이 있음" >&2; exit 1; }
mkdir -p "$OUT"
git -C "$ROOT" archive HEAD | tar -x -C "$OUT"
sed -i.bak "s#github.com/woon-kil/rag-eval-portfolio.git && cd rag-eval-portfolio#github.com/$REPO.git \&\& cd ${REPO#*/}#" "$OUT/README.md"
rm "$OUT/README.md.bak"
grep -q "github.com/$REPO.git" "$OUT/README.md" || { echo "README clone 주소를 못 바꿈" >&2; exit 1; }

# 원문 검사: 키는 지금 저장소의 색인(data/index/*/chunks.jsonl, gitignore)으로 만든다
(cd "$OUT" && find . -type f -not -path './.git/*' -print0) | PYTHONPATH="$ROOT/src" "$PY" -c '
import sys, numpy as np
from pathlib import Path
import ragkit.verify as V
root, out = Path(sys.argv[1]), Path(sys.argv[2])
keys = V.source_keys(root)
if keys is None:
    sys.exit("색인이 없어 원문 검사를 할 수 없음")
files = [f for f in sys.stdin.buffer.read().decode().split("\0") if f]
hits = []
for f in files:
    try:
        lines = (out / f).read_text(encoding="utf-8").splitlines()
    except (UnicodeDecodeError, IsADirectoryError):
        hits.append(f + " (텍스트 아님: 사람이 확인)"); continue
    for l in lines:
        ks = np.array(V._window_keys(l), dtype=np.int64)
        if ks.size and (keys[np.searchsorted(keys, ks).clip(max=len(keys) - 1)] == ks).any():
            hits.append(f); break
print(f"원문 검사: 파일 {len(files)}개, 원문 일치 {len(hits)}개, 키 {len(keys)}개")
sys.exit(("멈춤: " + ", ".join(hits)) if hits else 0)
' "$ROOT" "$OUT"

cd "$OUT"
git init -q -b main
git add -A
git -c user.name="$(git -C "$ROOT" config user.name)" -c user.email="$(git -C "$ROOT" config user.email)" \
  commit -q -m "사내 규정 RAG + 자동 평가 파이프라인 (공개본, 원본 저장소 $(git -C "$ROOT" rev-parse --short HEAD))"
git log --oneline
