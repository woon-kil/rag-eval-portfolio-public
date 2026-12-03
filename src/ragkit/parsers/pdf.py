"""디지털 PDF 파서(PyMuPDF). 스캔 PDF는 OCR 어댑터를 따로 붙인다."""

from __future__ import annotations

import re
from pathlib import Path

from .base import Block, BlockType, ParsedDocument, ParserUnavailable, table_to_markdown


def _reading_order(words: list) -> list:
    """단어를 줄 단위로 묶은 뒤 줄마다 왼쪽→오른쪽으로 놓는다.

    윗변(y0)으로 정렬하면 같은 줄이라도 글꼴 크기가 다른 단어('17%', '▶')가 윗변이 1~2pt 높아
    줄 맨 앞으로 끌려간다(실제 별표에서 '직접비 17% 이내로'가 '17% … 직접비 이내로'로 뒤섞임).
    세로 중심이 현재 줄의 중심에서 글자 높이의 절반 안이면 같은 줄로 본다."""
    if not words:
        return []
    ws = sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    lines: list[list] = [[ws[0]]]
    for w in ws[1:]:
        cur = lines[-1]
        yc = sum((x[1] + x[3]) / 2 for x in cur) / len(cur)
        h = min(x[3] - x[1] for x in cur + [w])
        if abs((w[1] + w[3]) / 2 - yc) <= h / 2:
            cur.append(w)
        else:
            lines.append([w])
    return [w for line in lines for w in sorted(line, key=lambda x: x[0])]


def _line_count(words: list) -> int:
    return len({round((w[1] + w[3]) / 2) // 4 for w in words}) if words else 0


def _looks_collapsed(page, tbl, words: list) -> bool:
    """안쪽 가로선을 못 찾아 여러 행이 한 행으로 뭉친 표인가(I-006).

    점선 등으로 그린 안쪽 선을 lines 전략이 놓치면 13x4 표가 2x2로 잡히고, 한 셀에 여러 행의 값이
    쌓인다. 셀 하나에 줄바꿈된 긴 문장(정상)과 구분하려고, 행이 3개 이하이면서 같은 행에서
    4줄 이상 쌓인 셀이 2개 이상일 때만 뭉친 것으로 본다."""
    if tbl.row_count > 3:
        return False
    for row in tbl.rows:
        stacked = 0
        for bbox in row.cells:
            if bbox is None:
                continue
            x0, y0, x1, y1 = bbox
            inside = [w for w in words if x0 <= (w[0] + w[2]) / 2 <= x1 and y0 <= (w[1] + w[3]) / 2 <= y1]
            if _line_count(inside) >= 4:
                stacked += 1
        if stacked >= 2:
            return True
    return False


def _redetect_rows(page, tbl):
    """뭉친 표를 그 영역 안에서 행은 텍스트, 열은 선 기준으로 다시 찾는다.
    행이 늘고 열이 줄지 않을 때만 채택(열이 줄면 다른 열의 값이 섞이므로 버린다). 채택 못 하면 None."""
    try:
        alt = page.find_tables(clip=tbl.bbox, vertical_strategy="lines", horizontal_strategy="text").tables
    except Exception:
        return None
    best = max(alt, key=lambda t: t.row_count, default=None)
    if best is not None and best.row_count > tbl.row_count and best.col_count >= tbl.col_count:
        return best
    return None


def _split_stacked_rows(page, tbl) -> list[list[str]]:
    """열 경계는 원래 표대로 두고, 여러 행이 쌓인 행만 줄 단위로 나눈다(열이 맞게 잡힌 뭉친 표용).
    같은 행의 모든 칸 단어를 세로 중심으로 묶어, 묶음 하나를 새 행 하나로 만든다."""
    words = page.get_text("words")
    out: list[list[str]] = []
    for row in tbl.rows:
        cells = [c for c in row.cells]
        per_cell = []
        for bbox in cells:
            if bbox is None:
                per_cell.append([])
                continue
            x0, y0, x1, y1 = bbox
            per_cell.append([w for w in words if x0 <= (w[0] + w[2]) / 2 <= x1 and y0 <= (w[1] + w[3]) / 2 <= y1])
        stacked = sum(1 for ws in per_cell if _line_count(ws) >= 4) >= 2
        if not stacked:
            out.append([" ".join(w[4] for w in _reading_order(ws)) for ws in per_cell])
            continue
        lines = _reading_order([w for ws in per_cell for w in ws])
        # _reading_order가 줄 순서로 놓으므로, 세로 중심이 크게 바뀌는 곳에서 줄을 끊는다
        bands: list[list] = []
        for w in lines:
            yc = (w[1] + w[3]) / 2
            if bands and abs(yc - sum((x[1] + x[3]) / 2 for x in bands[-1]) / len(bands[-1])) <= (w[3] - w[1]) / 2:
                bands[-1].append(w)
            else:
                bands.append([w])
        for band in bands:
            new_row = []
            for bbox in cells:
                if bbox is None:
                    new_row.append("")
                    continue
                x0, _, x1, _ = bbox
                new_row.append(" ".join(w[4] for w in sorted(band, key=lambda x: x[0]) if x0 <= (w[0] + w[2]) / 2 <= x1))
            out.append(new_row)
    if out:
        keep = [c for c in range(max(len(r) for r in out)) if any(c < len(r) and r[c] for r in out)]
        out = [[r[c] if c < len(r) else "" for c in keep] for r in out]
    return [r for r in out if any(r)]


def _table_rows_from_words(page, tbl) -> list[list[str]]:
    """셀 텍스트를 셀 영역 안의 단어로 다시 만든다.

    find_tables().extract()는 '80,000'을 '80 000\\n,'처럼 글자 단위로 흩뜨리고
    빈 열을 만들어 내는 경우가 있다(금액이 많은 규정 표에 치명적). 단어 단위 추출
    (get_text("words"))는 원문을 보존하므로, 셀 경계 안의 단어를 순서대로 이어 붙인다.
    """
    words = page.get_text("words")  # (x0, y0, x1, y1, word, block, line, word_no)
    rows: list[list[str]] = []
    for row in tbl.rows:
        cells = []
        for bbox in row.cells:
            if bbox is None:            # 병합 셀
                cells.append("")
                continue
            x0, y0, x1, y1 = bbox
            inside = [w for w in words
                      if x0 <= (w[0] + w[2]) / 2 <= x1 and y0 <= (w[1] + w[3]) / 2 <= y1]
            cells.append(" ".join(w[4] for w in _reading_order(inside)))
        rows.append(cells)
    # 모든 행에서 비어 있는 열(탐지 오류로 생긴 가짜 열)은 버린다.
    if rows:
        keep = [c for c in range(max(len(r) for r in rows)) if any(c < len(r) and r[c] for r in rows)]
        rows = [[r[c] if c < len(r) else "" for c in keep] for r in rows]
    return [r for r in rows if any(r)]



def _dotted_lines(page, min_dots: int = 12, max_dot: float = 4.0, max_gap: float = 2.0,
                  min_len: float = 12.0) -> list:
    """점선 규칙선(I-032): 짧은 선분(점)이 한 줄에 촘촘히 늘어선 것을 긴 선 하나로 합친다.

    점선을 작은 선분 수백 개로 그린 PDF에서 find_tables가 행 경계를 못 찾아 행이 뭉친다.
    같은 y(가로) 또는 x(세로)에 max_dot보다 짧은 선분이 min_dots개 이상, 간격 max_gap 이하로 이어져
    길이가 min_len 이상이면 그 구간을 선으로 본다. 글자를 선으로 그린 획은 개수·간격 조건에서 걸러진다.
    """
    import pymupdf
    rows: dict = {}
    cols: dict = {}
    for d in page.get_drawings():
        for it in d["items"]:
            if it[0] != "l":
                continue
            a, b = it[1], it[2]
            if abs(a.y - b.y) < 0.3 and abs(b.x - a.x) < max_dot:
                rows.setdefault(round(a.y * 2) / 2, []).append((min(a.x, b.x), max(a.x, b.x)))
            elif abs(a.x - b.x) < 0.3 and abs(b.y - a.y) < max_dot:
                cols.setdefault(round(a.x * 2) / 2, []).append((min(a.y, b.y), max(a.y, b.y)))
    lines = []
    for horizontal, groups in ((True, rows), (False, cols)):
        for pos, segs in groups.items():
            if len(segs) < min_dots:
                continue
            segs.sort()
            run = [segs[0]]
            for s in segs[1:] + [(float("inf"), float("inf"))]:
                if s[0] - run[-1][1] <= max_gap:
                    run.append(s)
                    continue
                lo, hi = run[0][0], max(e for _, e in run)
                if len(run) >= min_dots and hi - lo >= min_len:
                    lines.append((pymupdf.Point(lo, pos), pymupdf.Point(hi, pos)) if horizontal
                                 else (pymupdf.Point(pos, lo), pymupdf.Point(pos, hi)))
                run = [s]
    return lines



class PyMuPdfParser:
    name = "pymupdf"
    extensions = (".pdf",)

    def __init__(self, strip_header_footer_px: float = 40.0):
        # 페이지 위·아래 여백에 있는 머리글·쪽번호를 제거하기 위한 높이(포인트)
        self.margin = strip_header_footer_px

    def parse(self, path: Path, doc_id: str) -> ParsedDocument:
        try:
            import pymupdf
        except ImportError as exc:
            raise ParserUnavailable("pip install 'ragkit[pdf]'로 PyMuPDF를 설치하세요") from exc

        doc = ParsedDocument(doc_id=doc_id, source_path=str(path), parser=self.name)
        with pymupdf.open(path) as pdf:
            for page_no, page in enumerate(pdf, start=1):
                height = page.rect.height
                table_rects = []
                items: list[tuple[float, float, Block]] = []   # (y0, x0, 블록): 페이지 안 위치 순서로 낸다
                try:
                    words = page.get_text("words")
                    dotted = _dotted_lines(page)                       # I-032: 점선 행 경계
                    found = page.find_tables(add_lines=dotted) if dotted else page.find_tables()
                    for tbl in found.tables:
                        rows = None
                        if _looks_collapsed(page, tbl, words):          # I-006: 안쪽 선을 못 찾아 행이 뭉친 표
                            alt = _redetect_rows(page, tbl)
                            rows = _table_rows_from_words(page, alt) if alt is not None else _split_stacked_rows(page, tbl)
                        if rows is None:
                            rows = _table_rows_from_words(page, tbl)
                        if rows:
                            items.append((tbl.bbox[1], tbl.bbox[0],
                                          Block(BlockType.TABLE, table_to_markdown(rows), page=page_no)))
                            table_rects.append(pymupdf.Rect(tbl.bbox))
                except Exception:
                    pass  # 표 탐지 실패 시 텍스트만 추출
                for x0, y0, x1, y1, text, *_ in page.get_text("blocks"):
                    if y1 < self.margin or y0 > height - self.margin:
                        continue
                    if any(pymupdf.Rect(x0, y0, x1, y1).intersects(r) for r in table_rects):
                        continue
                    text = re.sub(r"\s+", " ", text).strip()
                    if text:
                        items.append((y0, x0, Block(BlockType.PARAGRAPH, text, page=page_no)))
                # 표를 먼저 몰아 내면 표 위의 제목('[별표 3]')이 표 뒤로 밀린다.
                doc.blocks.extend(b for _, _, b in sorted(items, key=lambda t: (round(t[0], 1), t[1])))
        return doc
