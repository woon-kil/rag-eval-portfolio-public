"""P0 성공 기준 측정: manifest의 원문 파일에서 문서 수·기관 수·형식·표 포함 여부를 센다.

표 판정: 2행 2열 이상인 표가 하나라도 있으면 '표가 있는 문서'.
(HWP 문서는 제목 상자로 1x1 표를 자주 쓰므로 이를 빼야 과대 집계를 막는다.)
- HWP: OLE BodyText 레코드에서 HWPTAG_TABLE(77)의 행·열 수를 읽는다(olefile 필요).
- HWPX: Contents/section*.xml의 hp:tbl rowCnt·colCnt.
- PDF: PyMuPDF page.find_tables().
같은 sha256 파일은 한 문서로 센다. manifest의 dup_of·exclude가 있는 행은 세지 않는다.

사용: python scripts/measure_p0.py [--out data/raw/lawgo/tables.json]
필요한 모듈이 없는 형식은 건너뛰고 '미측정'으로 남긴다. 결과 파일을 형식별로 나눠 돌려도 합쳐진다.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import struct
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / "data" / "raw" / "lawgo" / "files"
MANIFEST = ROOT / "data" / "manifests" / "lawgo.csv"
HWPTAG_TABLE = 16 + 61


def hwp_tables(path: Path) -> list[tuple[int, int]]:
    import olefile
    ole = olefile.OleFileIO(str(path))
    header = ole.openstream("FileHeader").read()
    compressed = bool(struct.unpack_from("<I", header, 36)[0] & 1)
    out = []
    for entry in ole.listdir():
        if entry[0] != "BodyText":
            continue
        data = ole.openstream(entry).read()
        if compressed:
            data = zlib.decompress(data, -15)
        i = 0
        while i + 4 <= len(data):
            h = struct.unpack_from("<I", data, i)[0]
            tag, size = h & 0x3FF, (h >> 20) & 0xFFF
            i += 4
            if size == 0xFFF:
                size = struct.unpack_from("<I", data, i)[0]
                i += 4
            if tag == HWPTAG_TABLE and size >= 8:
                rows, cols = struct.unpack_from("<HH", data, i + 4)
                out.append((rows, cols))
            i += size
    ole.close()
    return out


def hwpx_tables(path: Path) -> list[tuple[int, int]]:
    out = []
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            if re.match(r"Contents/section\d+\.xml$", n):
                x = z.read(n).decode("utf-8", "replace")
                for m in re.finditer(r"<hp:tbl\b[^>]*>", x):
                    r = re.search(r'rowCnt="(\d+)"', m.group(0))
                    c = re.search(r'colCnt="(\d+)"', m.group(0))
                    out.append((int(r.group(1)) if r else 0, int(c.group(1)) if c else 0))
    return out


def pdf_tables(path: Path) -> list[tuple[int, int]]:
    import fitz
    out = []
    with fitz.open(path) as doc:
        for page in doc:
            for t in page.find_tables().tables:
                out.append((t.row_count, t.col_count))
    return out


READERS = {"hwp": hwp_tables, "hwpx": hwpx_tables, "pdf": pdf_tables}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "data" / "raw" / "lawgo" / "tables.json"))
    args = ap.parse_args()
    out_path = Path(args.out)
    result = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else {}
    for r in csv.DictReader(MANIFEST.open(encoding="utf-8")):
        f = FILES / f"{r['doc_id']}.{r['ext']}"
        try:
            tables = READERS[r["ext"]](f)
        except ModuleNotFoundError as exc:
            if r["doc_id"] not in result:
                result[r["doc_id"]] = {"status": f"미측정({exc.name} 없음)"}
            continue
        except Exception as exc:  # 손상 파일 등은 기록만 하고 계속
            result[r["doc_id"]] = {"status": f"오류: {type(exc).__name__}: {exc}"[:200]}
            continue
        real = [t for t in tables if t[0] >= 2 and t[1] >= 2]
        result[r["doc_id"]] = {"status": "ok", "tables": len(tables), "tables_2x2": len(real),
                               "max_shape": max(real, default=(0, 0))}
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")

    rows = list(csv.DictReader(MANIFEST.open(encoding="utf-8")))
    uniq = {}
    for r in rows:
        if r.get("dup_of") or r.get("exclude"):   # 잘못 붙은 중복 첨부, 내용 없는 껍데기 파일은 세지 않는다
            continue
        uniq.setdefault(r["sha256"], r)
    docs = list(uniq.values())
    ext = {}
    for r in docs:
        ext[r["ext"]] = ext.get(r["ext"], 0) + 1
    measured = [r for r in docs if result.get(r["doc_id"], {}).get("status") == "ok"]
    with_table = [r for r in measured if result[r["doc_id"]]["tables_2x2"] > 0]
    summary = {"files": len(rows), "unique_docs": len(docs), "orgs": len({r["org"] for r in docs}),
               "ext": ext, "measured": len(measured), "docs_with_table": len(with_table),
               "docs_with_table_by_ext": {e: sum(1 for r in with_table if r["ext"] == e) for e in ext},
               "errors": {k: v["status"] for k, v in result.items() if v["status"] != "ok"}}
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
