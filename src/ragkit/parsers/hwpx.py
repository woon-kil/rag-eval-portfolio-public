"""HWPX 파서(표준 라이브러리만 사용).

HWPX는 ZIP 안의 OWPML XML이다. 본문은 Contents/section*.xml에 있고,
문단은 <hp:p>, 텍스트는 <hp:t>, 표는 <hp:tbl> > <hp:tr> > <hp:tc>로 표현된다.
표는 칸마다 적힌 위치(hp:cellAddr)와 병합 크기(hp:cellSpan)로 rowCnt x colCnt 격자를 만든다(I-016:
예전 구현은 병합 셀을 펼치지 않아 병합이 있는 행의 칸이 왼쪽으로 밀렸다). 병합으로 덮인 칸은 빈칸.
2x2 미만 표(제목 상자·글상자)는 표로 내지 않고 안을 다시 걸어 문단·안쪽 표를 낸다(HWP 파서와 같은 규칙).
2x2 이상 표 안의 중첩 표는 바깥 칸 텍스트로 합친다.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from .base import Block, BlockType, ParsedDocument, table_to_markdown


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


# 본문이 아닌 컨트롤: 머리글·꼬리말·각주·미주. 본문 문단에 섞이지 않게 건너뛴다.
_SKIP = {"header", "footer", "footNote", "endNote"}
# <hp:t> 안에서 공백 역할을 하는 빈 요소. 뒤따르는 글자는 이 요소의 tail에 들어 있다.
_SPACE_ELEMS = {"tab", "lineBreak", "nbSpace", "fwSpace"}


def _collect(elem: ET.Element, out: list[str], in_t: bool, skip_tbl: bool = False) -> None:
    tag = _local(elem.tag)
    if tag in _SKIP:
        return
    if skip_tbl and tag == "tbl":
        out.append(" ")           # 표를 빼낸 자리: 앞뒤 글자가 붙지 않게
        return
    if tag in ("tbl", "tc"):
        out.append(" ")           # 칸 텍스트에 합쳐지는 중첩 표·칸의 경계
    if tag == "t":
        in_t = True
    if in_t and tag in _SPACE_ELEMS:
        out.append(" ")
    if in_t and elem.text:
        out.append(elem.text)
    for child in elem:
        _collect(child, out, in_t, skip_tbl)
        if in_t and child.tail:
            out.append(child.tail)
    if tag == "p":
        out.append(" ")               # 문단 경계(칸 안 여러 문단 포함): 글자가 붙지 않게


def _text_of(elem: ET.Element, skip_tbl: bool = False) -> str:
    out: list[str] = []
    _collect(elem, out, in_t=False, skip_tbl=skip_tbl)
    return re.sub(r"\s+", " ", "".join(out)).strip()


def _child(elem: ET.Element, name: str) -> ET.Element | None:
    return next((c for c in elem if _local(c.tag) == name), None)


def _cells(tbl: ET.Element) -> list[ET.Element]:
    """이 표의 칸만(중첩 표의 칸 제외)."""
    return [tc for tr in tbl if _local(tr.tag) == "tr" for tc in tr if _local(tc.tag) == "tc"]


def _table_grid(tbl: ET.Element) -> list[list[str]]:
    cells = _cells(tbl)
    try:
        n_rows, n_cols = int(tbl.get("rowCnt")), int(tbl.get("colCnt"))
    except (TypeError, ValueError):
        n_rows = n_cols = 0
    grid: dict[tuple[int, int], str] = {}
    seq_r = 0
    for tr in (c for c in tbl if _local(c.tag) == "tr"):
        seq_c = 0
        for tc in (c for c in tr if _local(c.tag) == "tc"):
            addr, span = _child(tc, "cellAddr"), _child(tc, "cellSpan")
            if addr is not None:
                r, c = int(addr.get("rowAddr", 0)), int(addr.get("colAddr", 0))
            else:                                   # 위치 정보가 없으면 순서대로 빈 칸에 놓는다
                while (seq_r, seq_c) in grid:
                    seq_c += 1
                r, c = seq_r, seq_c
            rs = int(span.get("rowSpan", 1)) if span is not None else 1
            cs = int(span.get("colSpan", 1)) if span is not None else 1
            for dr in range(rs):
                for dc in range(cs):
                    grid.setdefault((r + dr, c + dc), "")
            grid[(r, c)] = _text_of(tc)
            seq_c = c + cs
        seq_r += 1
    if not grid:
        return []
    n_rows = max(n_rows, max(r for r, _ in grid) + 1)
    n_cols = max(n_cols, max(c for _, c in grid) + 1)
    return [[grid.get((r, c), "") for c in range(n_cols)] for r in range(n_rows)]


def _section_order(name: str) -> int:
    m = re.search(r"section(\d+)\.xml$", name)
    return int(m.group(1)) if m else 0


class HwpxParser:
    name = "hwpx-stdlib"
    extensions = (".hwpx",)

    def parse(self, path: Path, doc_id: str) -> ParsedDocument:
        doc = ParsedDocument(doc_id=doc_id, source_path=str(path), parser=self.name)
        with zipfile.ZipFile(path) as zf:
            sections = sorted(
                (n for n in zf.namelist() if re.search(r"Contents/section\d+\.xml$", n)),
                key=_section_order,
            )
            if not sections:
                raise ValueError("Contents/section*.xml이 없음: HWPX가 아니거나 손상됨")
            for name in sections:
                root = ET.fromstring(zf.read(name))
                self._walk(root, doc, inside_table=False)
        return doc

    def _walk(self, elem: ET.Element, doc: ParsedDocument, inside_table: bool) -> None:
        for child in elem:
            tag = _local(child.tag)
            if tag in _SKIP:
                continue
            if tag == "tbl":
                self._emit_table(child, doc)
            elif tag == "p":
                # 표를 품은 문단: 표 밖 글자는 문단으로 남기고, 표는 따로 낸다
                if any(_local(d.tag) == "tbl" for d in child.iter()):
                    outer = _text_of(child, skip_tbl=True)
                    if outer:
                        doc.blocks.append(Block(BlockType.PARAGRAPH, outer))
                    self._walk(child, doc, inside_table)
                    continue
                text = _text_of(child)
                if text:
                    doc.blocks.append(Block(BlockType.PARAGRAPH, text))
            else:
                self._walk(child, doc, inside_table)

    def _emit_table(self, tbl: ET.Element, doc: ParsedDocument) -> None:
        grid = _table_grid(tbl)
        if len(grid) >= 2 and len(grid[0]) >= 2:
            doc.blocks.append(Block(BlockType.TABLE, table_to_markdown(grid)))
            return
        for tc in _cells(tbl):                  # 상자: 안을 다시 걸어 문단·안쪽 표를 낸다
            sub = _child(tc, "subList")
            self._walk(sub if sub is not None else tc, doc, inside_table=False)
