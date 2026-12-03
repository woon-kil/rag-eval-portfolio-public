"""파서 어댑터 공통 인터페이스.

모든 포맷은 공통 중간 표현(ParsedDocument: 제목·문단·표 블록의 목록)으로 바뀐 뒤 청킹된다.
파서를 교체 가능하게 두어 파서 비교 자체를 실험 항목으로 쓴다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Protocol


class BlockType(str, Enum):
    HEADING = "heading"
    PARAGRAPH = "paragraph"
    TABLE = "table"


@dataclass
class Block:
    type: BlockType
    text: str                       # 표는 Markdown 표 문자열
    level: int = 0                  # 제목 수준(1=최상위). 문단·표는 0
    page: int | None = None         # 원본 페이지(알 수 있을 때만)


@dataclass
class ParsedDocument:
    doc_id: str
    source_path: str
    parser: str
    blocks: list[Block] = field(default_factory=list)

    def to_markdown(self) -> str:
        out: list[str] = []
        for b in self.blocks:
            if b.type is BlockType.HEADING:
                out.append("#" * max(1, min(b.level, 6)) + " " + b.text)
            else:
                out.append(b.text)
        return "\n\n".join(out)


class ParseStatus(str, Enum):
    OK = "ok"                # 1순위 파서 성공
    FALLBACK = "fallback"    # 대체 파서로 성공
    FAILED = "failed"        # 모든 파서 실패


@dataclass
class ParseResult:
    doc_id: str
    status: ParseStatus
    document: ParsedDocument | None
    tried: list[tuple[str, str]]    # (파서명, 오류 메시지 또는 "ok")


class ParserUnavailable(RuntimeError):
    """파서 의존성(라이브러리·외부 명령)이 설치되지 않음."""


class ParserAdapter(Protocol):
    name: str
    extensions: tuple[str, ...]

    def parse(self, path: Path, doc_id: str) -> ParsedDocument: ...


def table_to_markdown(rows: list[list[str]]) -> str:
    """2차원 셀 배열을 Markdown 표로 바꾼다. 첫 행을 헤더로 쓴다."""
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    norm = [[(c or "").replace("|", "\\|").replace("\n", " ").strip() for c in r] + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(norm[0]) + " |", "| " + " | ".join(["---"] * width) + " |"]
    lines += ["| " + " | ".join(r) + " |" for r in norm[1:]]
    return "\n".join(lines)


def parse_with_fallback(path: Path, doc_id: str, adapters: list[ParserAdapter]) -> ParseResult:
    """확장자가 맞는 파서를 순서대로 시도한다. 실패 문서도 결과로 남겨 조용히 빠지지 않게 한다."""
    suffix = path.suffix.lower()
    candidates = [a for a in adapters if suffix in a.extensions]
    tried: list[tuple[str, str]] = []
    for i, adapter in enumerate(candidates):
        try:
            doc = adapter.parse(path, doc_id)
            if not doc.blocks:
                raise ValueError("추출된 블록이 없음")
            tried.append((adapter.name, "ok"))
            status = ParseStatus.OK if i == 0 else ParseStatus.FALLBACK
            return ParseResult(doc_id, status, doc, tried)
        except Exception as exc:  # 파서별 예외를 모두 기록하고 다음 파서로
            tried.append((adapter.name, f"{type(exc).__name__}: {exc}"))
    if not candidates:
        tried.append(("-", f"'{suffix}'를 처리할 파서가 없음"))
    return ParseResult(doc_id, ParseStatus.FAILED, None, tried)
