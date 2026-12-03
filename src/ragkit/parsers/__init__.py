from .base import (
    Block,
    BlockType,
    ParsedDocument,
    ParseResult,
    ParseStatus,
    ParserAdapter,
    ParserUnavailable,
    parse_with_fallback,
    table_to_markdown,
)
from .hwp import Hwp5HtmlParser, Hwp5TxtParser, LibreOfficeHwpxParser
from .hwpx import HwpxParser
from .pdf import PyMuPdfParser

REGISTRY: dict[str, type] = {
    HwpxParser.name: HwpxParser,
    PyMuPdfParser.name: PyMuPdfParser,
    Hwp5HtmlParser.name: Hwp5HtmlParser,
    Hwp5TxtParser.name: Hwp5TxtParser,
    LibreOfficeHwpxParser.name: LibreOfficeHwpxParser,
}


def build_adapters(names: list[str]) -> list[ParserAdapter]:
    """설정의 parser.chain(우선순위 순 이름 목록)으로 어댑터 인스턴스를 만든다."""
    unknown = [n for n in names if n not in REGISTRY]
    if unknown:
        raise KeyError(f"알 수 없는 파서: {unknown} (등록: {sorted(REGISTRY)})")
    return [REGISTRY[n]() for n in names]


__all__ = [
    "Block", "BlockType", "ParsedDocument", "ParseResult", "ParseStatus", "ParserAdapter",
    "ParserUnavailable", "parse_with_fallback", "table_to_markdown", "HwpxParser",
    "PyMuPdfParser", "Hwp5HtmlParser", "Hwp5TxtParser", "LibreOfficeHwpxParser", "REGISTRY", "build_adapters",
]
