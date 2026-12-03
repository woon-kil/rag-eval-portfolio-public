"""HWP(v5 바이너리) 파서 어댑터.

외부 도구를 감싸는 얇은 어댑터다. 설치되지 않았으면 ParserUnavailable을 던져
parse_with_fallback이 다음 파서(예: LibreOffice로 HWPX 변환 후 파싱)로 넘어가게 한다.

- hwp5html: pyhwp의 hwp5html로 XHTML을 만든 뒤 표 구조(병합 셀 포함)를 살려 블록으로 바꾼다. 1순위.
- hwp5txt: 텍스트만. 표·글상자 안 문단을 버린다(파싱 1회차 검증 V2에서 확인). 기준선·대체용.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from .base import Block, BlockType, ParsedDocument, ParserUnavailable, table_to_markdown
from .hwpx import HwpxParser


def _find(cmd: str) -> str | None:
    """현재 Python 환경의 bin을 먼저 본다(.venv를 PATH에 넣지 않아도 동작, I-018)."""
    local = Path(sys.executable).parent / cmd
    return str(local) if local.exists() else shutil.which(cmd)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _classes(e: ET.Element) -> set[str]:
    return set((e.get("class") or "").split())


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\r", " ")).strip()


def _text(e: ET.Element, skip_tables: bool = False) -> str:
    """요소 아래 텍스트. skip_tables면 표 하위는 빼고(표 밖 문단 텍스트용) tail은 유지한다."""
    parts: list[str] = []

    def rec(x: ET.Element) -> None:
        if skip_tables and _local(x.tag) == "table":
            return
        if x.text:
            parts.append(x.text)
        for c in x:
            rec(c)
            if c.tail:
                parts.append(c.tail)
        if _local(x.tag) == "p":
            parts.append(" ")

    rec(e)
    return _norm("".join(parts))


def _table_grid(table: ET.Element) -> list[list[str]]:
    """rowspan·colspan을 펼친 격자. 병합으로 덮인 칸은 빈 문자열. 중첩 표의 행은 바깥 표에 섞지 않는다."""
    rows = [tr for tr in table if _local(tr.tag) == "tr"]
    for sec in (c for c in table if _local(c.tag) in ("tbody", "thead")):
        rows += [tr for tr in sec if _local(tr.tag) == "tr"]
    grid: dict[tuple[int, int], str] = {}
    for r, tr in enumerate(rows):
        c = 0
        for td in (x for x in tr if _local(x.tag) in ("td", "th")):
            while (r, c) in grid:
                c += 1
            rs, cs = int(td.get("rowspan") or 1), int(td.get("colspan") or 1)
            for dr in range(rs):
                for dc in range(cs):
                    grid[(r + dr, c + dc)] = ""
            grid[(r, c)] = _text(td)
            c += cs
    if not grid:
        return []
    n_rows = max(r for r, _ in grid) + 1
    n_cols = max(c for _, c in grid) + 1
    return [[grid.get((r, c), "") for c in range(n_cols)] for r in range(n_rows)]


def _direct_cells(table: ET.Element) -> list[ET.Element]:
    rows = [tr for tr in table if _local(tr.tag) == "tr"]
    for sec in (c for c in table if _local(c.tag) in ("tbody", "thead")):
        rows += [tr for tr in sec if _local(tr.tag) == "tr"]
    return [td for tr in rows for td in tr if _local(td.tag) in ("td", "th")]


def xhtml_to_blocks(xhtml: str) -> list[Block]:
    """hwp5html의 index.xhtml을 블록 목록으로. 머리말·꼬리말 영역(HeaderArea·FooterArea)은 건너뛴다.
    2행×2열 미만 표(제목 상자·글상자)는 표로 내지 않고 그 안을 다시 걸어 문단·안쪽 표를 낸다.
    2x2 이상 표 안의 중첩 표는 바깥 셀 텍스트로 합친다(의도된 단순화)."""
    root = ET.fromstring(xhtml)
    blocks: list[Block] = []

    def emit_table(t: ET.Element) -> None:
        grid = _table_grid(t)
        if len(grid) >= 2 and grid and len(grid[0]) >= 2:
            blocks.append(Block(BlockType.TABLE, table_to_markdown(grid)))
            return
        # 2x2 미만은 '상자'(제목 상자·글상자). 문서는 진짜 표를 상자 안에 넣는 경우가 많으므로
        # 칸 내용을 납작하게 만들지 않고 다시 걸어, 안쪽 문단은 문단으로·안쪽 표는 표로 낸다.
        for cell in _direct_cells(t):
            walk(cell)

    def walk(e: ET.Element) -> None:
        for c in e:
            tag = _local(c.tag)
            # 실제 구조: Section > HeaderPageFooter > (HeaderArea, Page, FooterArea). 본문은 Page.
            if tag == "div" and _classes(c) & {"HeaderArea", "FooterArea"}:
                continue
            if tag == "table":
                emit_table(c)
            elif tag == "p":
                outer = _text(c, skip_tables=True)
                if outer:
                    blocks.append(Block(BlockType.PARAGRAPH, outer))
                for t in c.iter():
                    if _local(t.tag) == "table" and not any(
                            _local(a.tag) == "table" for a in _ancestors(c, t)):
                        emit_table(t)
            else:
                walk(c)

    walk(root)
    return blocks


def _ancestors(top: ET.Element, target: ET.Element) -> list[ET.Element]:
    """top 아래에서 target의 조상(top 제외, target 제외). 최상위 표만 고르려고 쓴다."""
    path: list[ET.Element] = []

    def rec(x: ET.Element) -> bool:
        for c in x:
            if c is target:
                return True
            path.append(c)
            if rec(c):
                return True
            path.pop()
        return False

    rec(top)
    return path


class Hwp5HtmlParser:
    """pyhwp의 hwp5html로 XHTML을 만든 뒤 표 구조를 살려 파싱한다."""

    name = "hwp5html"
    extensions = (".hwp",)

    def parse(self, path: Path, doc_id: str) -> ParsedDocument:
        exe = _find("hwp5html")
        if not exe:
            raise ParserUnavailable("hwp5html이 없음: pip install pyhwp")
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([exe, "--output", str(Path(tmp) / "out"), str(path.resolve())],
                           capture_output=True, timeout=300, check=True, cwd=tmp)
            xhtml = (Path(tmp) / "out" / "index.xhtml").read_text(encoding="utf-8")
        doc = ParsedDocument(doc_id=doc_id, source_path=str(path), parser=self.name)
        doc.blocks = xhtml_to_blocks(xhtml)
        return doc


class Hwp5TxtParser:
    """pyhwp의 hwp5txt 명령으로 텍스트만 추출한다. 표 구조는 잃는다(기준선용)."""

    name = "hwp5txt"
    extensions = (".hwp",)

    def parse(self, path: Path, doc_id: str) -> ParsedDocument:
        exe = _find("hwp5txt")
        if not exe:
            raise ParserUnavailable("hwp5txt가 없음: pip install pyhwp")
        out = subprocess.run([exe, str(path)], capture_output=True, text=True, timeout=120, check=True).stdout
        doc = ParsedDocument(doc_id=doc_id, source_path=str(path), parser=self.name)
        for para in (p.strip() for p in out.split("\n")):
            if para:
                doc.blocks.append(Block(BlockType.PARAGRAPH, para))
        return doc


class LibreOfficeHwpxParser:
    """LibreOffice로 HWP를 HWPX로 변환한 뒤 HwpxParser로 파싱하는 대체 경로.

    LibreOffice에 HWP 가져오기 필터(예: H2Orestart 확장)가 설치돼 있어야 한다.
    """

    name = "libreoffice->hwpx"
    extensions = (".hwp",)

    def parse(self, path: Path, doc_id: str) -> ParsedDocument:
        exe = shutil.which("soffice") or shutil.which("libreoffice")
        if not exe:
            raise ParserUnavailable("LibreOffice(soffice)가 없음")
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(
                [exe, "--headless", "--convert-to", "hwpx", "--outdir", tmp, str(path)],
                capture_output=True, timeout=300, check=True,
            )
            converted = Path(tmp) / (path.stem + ".hwpx")
            if not converted.exists():
                raise RuntimeError("HWPX 변환 결과가 없음: HWP 가져오기 필터 설치 여부 확인")
            doc = HwpxParser().parse(converted, doc_id)
        doc.parser = self.name
        doc.source_path = str(path)
        return doc
