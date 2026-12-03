"""실제 원문으로 파서 체인을 돌리는 통합 테스트. 원문(data/raw, git 제외)이 있는 기기에서만 실행된다.

단위 테스트는 XHTML→블록 변환만 보므로, hwp5html 실행 자체가 깨져도 통과했다(I-020).
형식별로 한 건씩 실제 파일을 1순위 파서로 파싱해 대체 파서로 넘어가지 않는지 확인한다.
"""

import csv
from pathlib import Path

import pytest

from ragkit.config import load_config
from ragkit.parsers import build_adapters, parse_with_fallback

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "data" / "manifests" / "lawgo.csv"
FILES = ROOT / "data" / "raw" / "lawgo" / "files"
EXPECTED = {"hwp": "hwp5html", "hwpx": "hwpx-stdlib", "pdf": "pymupdf"}


def _samples():
    rows = [r for r in csv.DictReader(MANIFEST.open(encoding="utf-8")) if not r["dup_of"] and not r["exclude"]]
    picked = {}
    for r in rows:
        f = FILES / f"{r['doc_id']}.{r['ext']}"
        if r["ext"] not in picked and f.exists():
            picked[r["ext"]] = f
    return picked


@pytest.mark.skipif(not FILES.exists(), reason="원문 파일이 없는 기기(data/raw는 git 제외)")
@pytest.mark.parametrize("ext", sorted(EXPECTED))
def test_first_choice_parser_really_works_on_real_file(ext):
    f = _samples().get(ext)
    if f is None:
        pytest.skip(f"{ext} 원문 없음")
    chain = load_config(ROOT / "configs" / "base.yaml")["parser"]["chain"]
    res = parse_with_fallback(f, "it", build_adapters(chain))
    assert res.status.value == "ok", res.tried          # fallback이면 1순위 파서가 실제로 깨진 것
    assert res.tried[-1][0] == EXPECTED[ext]
    assert len(res.document.to_markdown()) > 20
