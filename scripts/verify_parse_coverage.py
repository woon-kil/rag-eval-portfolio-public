"""파싱 결과 검증용 독립 추출기: 파서 코드와 다른 구현으로 원문 텍스트를 뽑아 파싱 결과의 내용 누락을 잰다.

- HWP: OLE BodyText의 PARA_TEXT 레코드를 직접 판독(표·글상자 안 문단 포함)
- HWPX: Contents/section*.xml의 <hp:t> 텍스트
- PDF: pypdf (파서는 PyMuPDF)
지표: 독립 추출 토큰(한글 덩어리·숫자) 중 파싱 결과에 있는 비율, 숫자 토큰만의 비율,
      PDF는 띄어쓰기 차이를 피하려고 한글 문자 단위 재현율도 함께 본다.

이 스크립트는 파이프라인에서 쓰지 않는다(쓰면 독립성이 사라진다). 검증 때만 별도 환경에서 실행:
  python3 -m venv /tmp/vpdf && /tmp/vpdf/bin/pip install pypdf olefile
  /tmp/vpdf/bin/python scripts/verify_parse_coverage.py data/parsed/<index_hash>
"""

from __future__ import annotations

import csv
import json
import re
import statistics
import struct
import sys
import zipfile
import zlib
from pathlib import Path

import olefile
import pypdf

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / "data" / "raw" / "lawgo" / "files"
MANIFEST = ROOT / "data" / "manifests" / "lawgo.csv"


def hwp_text(p: Path) -> str:
    ole = olefile.OleFileIO(str(p))
    comp = struct.unpack_from("<I", ole.openstream("FileHeader").read(), 36)[0] & 1
    out = []
    for e in ole.listdir():
        if e[0] != "BodyText":
            continue
        d = ole.openstream(e).read()
        d = zlib.decompress(d, -15) if comp else d
        i = 0
        while i + 4 <= len(d):
            h = struct.unpack_from("<I", d, i)[0]
            tag, sz = h & 0x3FF, (h >> 20) & 0xFFF
            i += 4
            if sz == 0xFFF:
                sz = struct.unpack_from("<I", d, i)[0]
                i += 4
            if tag == 67:  # HWPTAG_PARA_TEXT
                out.append(d[i:i + sz].decode("utf-16le", "ignore"))
            i += sz
    return " ".join(out)


def hwpx_text(p: Path) -> str:
    z = zipfile.ZipFile(p)
    return " ".join(" ".join(re.findall(r"<hp:t>([^<]*)</hp:t>", z.read(n).decode("utf-8", "replace")))
                    for n in z.namelist() if re.match(r"Contents/section\d+\.xml$", n))


def pdf_text(p: Path) -> str:
    return " ".join(pg.extract_text() or "" for pg in pypdf.PdfReader(str(p)).pages)


def tokens(s: str) -> list[str]:
    return re.findall(r"[가-힣]+|\d[\d,.]*\d|\d", s)


def main(parsed_dir: str) -> int:
    d = Path(parsed_dir)
    rows = [r for r in csv.DictReader(MANIFEST.open(encoding="utf-8")) if not r.get("dup_of") and not r.get("exclude")]
    per = []
    for r in rows:
        src = {"hwp": hwp_text, "hwpx": hwpx_text, "pdf": pdf_text}[r["ext"]](FILES / f"{r['doc_id']}.{r['ext']}")
        got_md = (d / f"{r['doc_id']}.md").read_text(encoding="utf-8")
        got = set(tokens(got_md))
        ref = tokens(src)
        nums = [t for t in ref if t[0].isdigit()]
        hangul = re.sub(r"[^가-힣]", "", src)
        got_chars = set(re.sub(r"\s", "", got_md))
        per.append({"doc_id": r["doc_id"], "ext": r["ext"], "ref_tokens": len(ref),
                    "token_recall": round(sum(t in got for t in ref) / max(1, len(ref)), 4),
                    "number_recall": round(sum(t in got for t in nums) / max(1, len(nums)), 4),
                    "char_recall": round(sum(c in got_chars for c in hangul) / max(1, len(hangul)), 4)})
    summary = {}
    for e in sorted({x["ext"] for x in per}):
        v = [x for x in per if x["ext"] == e]
        summary[e] = {k: {"min": min(x[k] for x in v), "median": statistics.median(x[k] for x in v)}
                      for k in ("token_recall", "number_recall", "char_recall")}
        summary[e]["docs"] = len(v)
        summary[e]["token_recall_below_0.95"] = sum(1 for x in v if x["token_recall"] < 0.95)
    (d / "coverage_verify.json").write_text(json.dumps({"summary": summary, "docs": per}, ensure_ascii=False, indent=1),
                                            encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "data" / "parsed" / "0c4a3c8c70a7")))
