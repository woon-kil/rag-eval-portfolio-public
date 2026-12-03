import zipfile
from pathlib import Path

import pytest

from ragkit.parsers import (
    BlockType,
    HwpxParser,
    ParseStatus,
    ParserUnavailable,
    PyMuPdfParser,
    build_adapters,
    parse_with_fallback,
    table_to_markdown,
)

NS = 'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph" xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section"'


def make_hwpx(path: Path) -> Path:
    section = f"""<?xml version="1.0" encoding="UTF-8"?>
<hs:sec {NS}>
  <hp:p><hp:run><hp:t>제5조(국내 출장 여비) </hp:t><hp:t>숙박비는 실비로 지급한다.</hp:t></hp:run></hp:p>
  <hp:p><hp:run><hp:tbl>
    <hp:tr><hp:tc><hp:subList><hp:p><hp:run><hp:t>구분</hp:t></hp:run></hp:p></hp:subList></hp:tc>
           <hp:tc><hp:subList><hp:p><hp:run><hp:t>상한</hp:t></hp:run></hp:p></hp:subList></hp:tc></hp:tr>
    <hp:tr><hp:tc><hp:subList><hp:p><hp:run><hp:t>광역시</hp:t></hp:run></hp:p></hp:subList></hp:tc>
           <hp:tc><hp:subList><hp:p><hp:run><hp:t>80,000원</hp:t></hp:run></hp:p></hp:subList></hp:tc></hp:tr>
  </hp:tbl></hp:run></hp:p>
  <hp:p><hp:run><hp:t>제7조(여비의 정산) 7일 이내에 정산한다.</hp:t></hp:run></hp:p>
</hs:sec>"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/hwp+zip")
        zf.writestr("Contents/section0.xml", section)
    return path


def test_table_to_markdown_pads_and_escapes():
    md = table_to_markdown([["a", "b|c"], ["1"]])
    assert md.splitlines()[0] == "| a | b\\|c |"
    assert md.splitlines()[2] == "| 1 |  |"


def test_hwpx_extracts_paragraphs_and_table(tmp_path):
    doc = HwpxParser().parse(make_hwpx(tmp_path / "t.hwpx"), "d1")
    types = [b.type for b in doc.blocks]
    assert types == [BlockType.PARAGRAPH, BlockType.TABLE, BlockType.PARAGRAPH]
    assert doc.blocks[0].text == "제5조(국내 출장 여비) 숙박비는 실비로 지급한다."
    assert "| 광역시 | 80,000원 |" in doc.blocks[1].text
    # 표 안의 셀 텍스트가 문단으로 중복 추출되지 않아야 한다
    assert sum("광역시" in b.text for b in doc.blocks) == 1


def test_hwpx_keeps_text_after_tab_and_linebreak(tmp_path):
    # 회귀 테스트: <hp:t> 안 빈 요소 뒤 글자(tail)가 사라지던 버그
    sec = f"""<hs:sec {NS}>
<hp:p><hp:run><hp:t>제1조<hp:tab/>목적</hp:t></hp:run></hp:p>
<hp:p><hp:run><hp:t>첫 줄<hp:lineBreak/>둘째 줄</hp:t></hp:run></hp:p></hs:sec>"""
    p = tmp_path / "r.hwpx"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("Contents/section0.xml", sec)
    texts = [b.text for b in HwpxParser().parse(p, "d").blocks]
    assert texts == ["제1조 목적", "첫 줄 둘째 줄"]


def test_hwpx_skips_header_footer_and_footnotes(tmp_path):
    # 회귀 테스트: 머리글 텍스트가 본문 첫 문단에 붙던 버그
    sec = f"""<hs:sec {NS}>
<hp:p><hp:run><hp:ctrl><hp:header><hp:subList><hp:p><hp:run><hp:t>머리글 기관명</hp:t></hp:run></hp:p></hp:subList></hp:header></hp:ctrl>
<hp:t>제1조 목적</hp:t><hp:ctrl><hp:footNote><hp:subList><hp:p><hp:run><hp:t>각주 내용</hp:t></hp:run></hp:p></hp:subList></hp:footNote></hp:ctrl></hp:run></hp:p></hs:sec>"""
    p = tmp_path / "h.hwpx"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("Contents/section0.xml", sec)
    texts = [b.text for b in HwpxParser().parse(p, "d").blocks]
    assert texts == ["제1조 목적"]


def test_hwpx_rejects_non_hwpx(tmp_path):
    p = tmp_path / "bad.hwpx"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("readme.txt", "x")
    with pytest.raises(ValueError):
        HwpxParser().parse(p, "d")


class Failing:
    name = "failing"
    extensions = (".hwpx",)

    def parse(self, path, doc_id):
        raise ParserUnavailable("not installed")


def test_fallback_records_status(tmp_path):
    p = make_hwpx(tmp_path / "t.hwpx")
    first_ok = parse_with_fallback(p, "d", [HwpxParser(), Failing()])
    assert first_ok.status is ParseStatus.OK
    fallback = parse_with_fallback(p, "d", [Failing(), HwpxParser()])
    assert fallback.status is ParseStatus.FALLBACK
    assert fallback.tried[0][0] == "failing" and "ParserUnavailable" in fallback.tried[0][1]


def test_all_failed_is_recorded_not_dropped(tmp_path):
    p = make_hwpx(tmp_path / "t.hwpx")
    res = parse_with_fallback(p, "d", [Failing()])
    assert res.status is ParseStatus.FAILED and res.document is None and res.tried


def test_unknown_extension_is_failed(tmp_path):
    p = tmp_path / "x.docx"
    p.write_bytes(b"")
    res = parse_with_fallback(p, "d", [HwpxParser()])
    assert res.status is ParseStatus.FAILED


def test_build_adapters_from_config_names():
    adapters = build_adapters(["hwpx-stdlib", "pymupdf"])
    assert [a.name for a in adapters] == ["hwpx-stdlib", "pymupdf"]
    with pytest.raises(KeyError):
        build_adapters(["nope"])


def test_pdf_table_keeps_amounts_and_drops_phantom_columns(tmp_path):
    # 회귀 테스트: extract()가 '80,000'을 '80 000\n,'로 흩뜨리고 빈 열을 만들던 문제
    pymupdf = pytest.importorskip("pymupdf")
    p = tmp_path / "tbl.pdf"
    rows = [["Region", "Limit"], ["Metro", "80,000"], ["Other", "70,000"]]
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for r, row in enumerate(rows):
            for c, val in enumerate(row):
                rect = pymupdf.Rect(72 + c * 150, 150 + r * 25, 72 + (c + 1) * 150, 150 + (r + 1) * 25)
                page.draw_rect(rect, color=(0, 0, 0), width=1)
                page.insert_text((rect.x0 + 5, rect.y1 - 8), val)
        pdf.save(p)
    doc = PyMuPdfParser().parse(p, "d")
    tables = [b.text for b in doc.blocks if b.type is BlockType.TABLE]
    assert tables == ["| Region | Limit |\n| --- | --- |\n| Metro | 80,000 |\n| Other | 70,000 |"]
    # 표 안의 글자가 문단으로 중복 추출되지 않아야 한다
    assert not any("80,000" in b.text for b in doc.blocks if b.type is BlockType.PARAGRAPH)


def test_pdf_parser_extracts_text(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")
    p = tmp_path / "t.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((72, 200), "Article 7: settle within 7 days.")
        page.insert_text((72, 20), "HEADER 1")          # 위쪽 여백: 머리글로 제거돼야 함
        pdf.save(p)
    doc = PyMuPdfParser().parse(p, "d")
    texts = " ".join(b.text for b in doc.blocks)
    assert "settle within 7 days" in texts and "HEADER" not in texts
    assert doc.blocks[0].page == 1


# --- hwp5html XHTML → 블록 (표 구조 보존) ---
from ragkit.parsers.hwp import xhtml_to_blocks  # noqa: E402

# 실제 hwp5html 출력 구조: Section > HeaderPageFooter > (HeaderArea, Page, FooterArea)
_X = """<html xmlns="http://www.w3.org/1999/xhtml"><body><div class="Section"><div class="HeaderPageFooter">
<div class="HeaderArea"><p>머리말 제목</p></div>
<div class="Page">
<p>제1조 목적</p>
<p>앞글 <span class="TableControl"><table><tr><td><p>제목 상자</p></td></tr></table></span> 뒷글</p>
<p><span class="TableControl"><table>
 <tr><td rowspan="2"><p>구분</p></td><td colspan="2"><p>금액</p></td></tr>
 <tr><td><p>하한</p></td><td><p>상한</p></td></tr>
 <tr><td><p>1급</p></td><td><p>80,000원</p></td><td><p>1,200원</p>
   <table><tr><td><p>안쪽</p></td><td><p>표</p></td></tr><tr><td><p>a</p></td><td><p>b</p></td></tr></table></td></tr>
</table></span></p>
</div>
<div class="FooterArea"><p>꼬리말 쪽번호</p></div></div></div></body></html>"""


def test_hwp5html_keeps_table_grid_and_spans():
    blocks = xhtml_to_blocks(_X)
    texts = [b.text for b in blocks]
    assert "머리말 제목" not in " ".join(texts) and "꼬리말" not in " ".join(texts)   # 머리말·꼬리말 제외
    assert texts[0] == "제1조 목적"
    assert "앞글 뒷글" in texts and "제목 상자" in texts       # 1x1 표는 문단, 표 밖 글자 유지
    tables = [b for b in blocks if b.type.value == "table"]
    assert len(tables) == 1                                   # 중첩 표는 바깥 셀 안으로
    lines = tables[0].text.splitlines()
    assert lines[0] == "| 구분 | 금액 |  |"                    # colspan 펼침
    assert lines[2] == "|  | 하한 | 상한 |"                     # rowspan으로 덮인 칸은 빈칸
    assert "80,000원" in lines[3] and "1,200원 안쪽 표 a b" in lines[3]
    assert len(lines) == 4                                    # 안쪽 표의 행이 바깥 표에 섞이지 않음


def test_hwp5html_table_inside_box_stays_a_table():
    # 검증 V3에서 발견: 1x1 상자 안의 진짜 표가 문단으로 납작해지던 결함
    x = """<html xmlns="http://www.w3.org/1999/xhtml"><body><div class="Page">
    <p><span class="TableControl"><table><tr><td>
      <p>상자 제목</p>
      <p><span class="TableControl"><table><tr><td><p>등급</p></td><td><p>금액</p></td></tr>
        <tr><td><p>1급</p></td><td><p>30,000원</p></td></tr></table></span></p>
      <p>상자 끝 문단</p>
    </td></tr></table></span></p></div></body></html>"""
    blocks = xhtml_to_blocks(x)
    assert [b.type.value for b in blocks] == ["paragraph", "table", "paragraph"]
    assert blocks[1].text.splitlines()[2] == "| 1급 | 30,000원 |"


def test_pdf_cell_word_order_with_mixed_font_sizes(tmp_path):
    # 검증·실측에서 발견: 글꼴 크기가 다른 단어('17%')가 윗변이 높아 줄 맨 앞으로 끌려가던 결함
    pymupdf = pytest.importorskip("pymupdf")
    p = tmp_path / "mix.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        page.insert_text((72, 90), "TITLE 3")                       # 표 위 제목
        for r, (a, b) in enumerate([("Kind", "Rule"), ("Indirect", "")]):
            for c in range(2):
                rect = pymupdf.Rect(72 + c * 200, 120 + r * 30, 72 + (c + 1) * 200, 120 + (r + 1) * 30)
                page.draw_rect(rect, color=(0, 0, 0), width=1)
            page.insert_text((77, 120 + (r + 1) * 30 - 10), a, fontsize=11)
            if b:
                page.insert_text((277, 120 + (r + 1) * 30 - 10), b, fontsize=11)
        # 같은 줄에 작은 글자 'within' 'cost', 큰 글자 '17%'를 섞는다(기준선은 같고 윗변만 다름)
        y = 120 + 2 * 30 - 10
        page.insert_text((277, y), "within", fontsize=9)     # 277~300
        page.insert_text((303, y), "17%", fontsize=13)       # 303~329 (윗변이 약 4pt 높음)
        page.insert_text((332, y), "cost", fontsize=9)
        pdf.save(p)
    doc = PyMuPdfParser().parse(p, "d")
    assert doc.blocks[0].type is BlockType.PARAGRAPH and "TITLE 3" in doc.blocks[0].text   # 제목이 표보다 앞
    table = next(b.text for b in doc.blocks if b.type is BlockType.TABLE)
    assert "| Indirect | within 17% cost |" in table


def test_pdf_table_without_inner_row_lines_is_split_into_rows(tmp_path):
    # I-006: 안쪽 가로선이 없는 표(열 선·머리행 선만 있음)가 한 행으로 뭉쳐 값이 한 셀에 쌓이던 결함
    pymupdf = pytest.importorskip("pymupdf")
    p = tmp_path / "noinner.pdf"
    data = [("10,000", "1.7", "1.9"), ("20,000", "2.6", "2.8"), ("30,000", "3.4", "3.7"),
            ("40,000", "4.3", "4.6"), ("50,000", "5.1", "5.6")]
    x = [72, 192, 312, 432]
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        top, head, bottom = 100, 125, 125 + len(data) * 22 + 10
        page.draw_rect(pymupdf.Rect(x[0], top, x[-1], bottom), color=(0, 0, 0), width=1)
        page.draw_line((x[0], head), (x[-1], head), color=(0, 0, 0), width=1)     # 머리행 아래 선만
        for xx in x[1:-1]:
            page.draw_line((xx, top), (xx, bottom), color=(0, 0, 0), width=1)    # 열 선
        for c, h in enumerate(("Size", "Direct", "Indirect")):
            page.insert_text((x[c] + 5, head - 8), h, fontsize=10)
        for r, vals in enumerate(data):
            for c, v in enumerate(vals):
                page.insert_text((x[c] + 5, head + 18 + r * 22), v, fontsize=10)
        pdf.save(p)
    doc = PyMuPdfParser().parse(p, "d")
    lines = next(b.text for b in doc.blocks if b.type is BlockType.TABLE).splitlines()
    assert lines[0] == "| Size | Direct | Indirect |"
    assert "| 30,000 | 3.4 | 3.7 |" in lines and len(lines) == 2 + len(data)     # 행마다 한 줄, 값이 제 열에


def _tc(r, c, text, rs=1, cs=1, inner=""):
    return (f'<hp:tc><hp:subList><hp:p><hp:run><hp:t>{text}</hp:t></hp:run>{inner}</hp:p></hp:subList>'
            f'<hp:cellAddr colAddr="{c}" rowAddr="{r}"/><hp:cellSpan colSpan="{cs}" rowSpan="{rs}"/></hp:tc>')


def test_hwpx_merged_cells_box_and_outer_text(tmp_path):
    # I-016: 병합 셀을 펼치지 않아 칸이 왼쪽으로 밀리던 결함, 상자 표, 표 밖 글자, 중첩 표
    inner = ('<hp:tbl rowCnt="2" colCnt="2"><hp:tr>' + _tc(0, 0, "안1") + _tc(0, 1, "안2") + '</hp:tr><hp:tr>'
             + _tc(1, 0, "안3") + _tc(1, 1, "안4") + '</hp:tr></hp:tbl>')
    main = ('<hp:tbl rowCnt="3" colCnt="3">'
            '<hp:tr>' + _tc(0, 0, "구분", rs=2) + _tc(0, 1, "금액", cs=2) + '</hp:tr>'
            '<hp:tr>' + _tc(1, 1, "하한") + _tc(1, 2, "상한") + '</hp:tr>'
            '<hp:tr>' + _tc(2, 0, "1급") + _tc(2, 1, "80,000원") + _tc(2, 2, "90,000원", inner=inner) + '</hp:tr>'
            '</hp:tbl>')
    box = ('<hp:tbl rowCnt="1" colCnt="1"><hp:tr><hp:tc><hp:subList><hp:p><hp:run><hp:t>상자 제목</hp:t></hp:run></hp:p>'
           '<hp:p><hp:run>' + main + '</hp:run></hp:p></hp:subList>'
           '<hp:cellAddr colAddr="0" rowAddr="0"/><hp:cellSpan colSpan="1" rowSpan="1"/></hp:tc></hp:tr></hp:tbl>')
    xml = ('<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
           'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">'
           '<hp:p><hp:run><hp:t>앞글</hp:t>' + box + '<hp:t>뒷글</hp:t></hp:run></hp:p></hs:sec>')
    p = tmp_path / "m.hwpx"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("mimetype", "application/hwp+zip")
        zf.writestr("Contents/section0.xml", xml)
    doc = HwpxParser().parse(p, "m")
    assert [b.type.value for b in doc.blocks] == ["paragraph", "paragraph", "table"]
    assert doc.blocks[0].text == "앞글 뒷글" and doc.blocks[1].text == "상자 제목"      # 표 밖 글자, 상자는 문단
    lines = doc.blocks[2].text.splitlines()
    assert lines[0] == "| 구분 | 금액 |  |"                     # colspan 펼침
    assert lines[2] == "|  | 하한 | 상한 |"                      # rowspan으로 덮인 칸은 빈칸, 값이 제 열에
    assert lines[3].startswith("| 1급 | 80,000원 | 90,000원 안1 안2 안3 안4")   # 중첩 표는 바깥 칸 텍스트로
    assert len(lines) == 4                                       # 중첩 표 행이 바깥 표에 섞이지 않음


def _dotted_table_pdf(path):
    import pymupdf
    doc = pymupdf.open()
    page = doc.new_page()
    x0, x1, ys = 72, 400, [100, 130, 160, 190]
    shape = page.new_shape()
    for y in (ys[0], ys[-1]):
        shape.draw_line((x0, y), (x1, y))
    for x in (x0, 200, x1):
        shape.draw_line((x, ys[0]), (x, ys[-1]))
    shape.finish(width=0.5)
    for y in ys[1:-1]:                        # 점선: 0.5pt 선분을 1.2pt 간격으로, 점마다 따로 그린 경로(실제 PDF와 같음)
        x = x0
        while x < x1:
            shape.draw_line((x, y), (x + 0.5, y))
            shape.finish(width=0.3)
            x += 1.2
    shape.commit()
    for i, (a, b) in enumerate([("G1", "80,000"), ("G2", "70,000"), ("G3", "60,000")]):
        page.insert_text((80, ys[i] + 20), a)
        page.insert_text((210, ys[i] + 20), b)
    doc.save(path)


def test_pdf_dotted_lines_detected(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")
    from ragkit.parsers import pdf as P
    f = tmp_path / "dotted.pdf"
    _dotted_table_pdf(f)
    lines = P._dotted_lines(pymupdf.open(f)[0])
    assert sorted(round(a.y) for a, b in lines) == [130, 160]            # 점선 2개를 긴 선으로
    assert all(round(a.x) == 72 and round(b.x) == 400 for a, b in lines)


REAL_DOTTED = Path(__file__).parents[1] / "data/raw/lawgo/files/lawgo-byl3314447-170117733.pdf"


@pytest.mark.skipif(not REAL_DOTTED.exists(), reason="원문 PDF가 있는 기기에서만")
def test_pdf_real_dotted_table_rows(monkeypatch):
    from ragkit import quality
    from ragkit.parsers import pdf as P
    rows = lambda: quality.parse_markdown_table(next(
        b.text for b in P.PyMuPdfParser().parse(REAL_DOTTED, "d").blocks if b.type.value == "table"))
    assert len(rows()) == 10 and rows()[4][1] == "야간근로"           # 공무직 보수표: 점선으로 나뉜 10행
    monkeypatch.setattr(P, "_dotted_lines", lambda page, **k: [])    # 결함 주입: 점선 규칙 끄면 I-032 재현
    assert len(rows()) == 5
