"""검수 나누기(P-016): 사람이 반드시 볼 문항(위험 표시)과 표본만 볼 문항을 정한다.

위험 표시(하나라도 있으면 사람 필수):
- 단서·예외: 근거 줄에 '다만·단,·다음 각 호·제외·그러하지 아니' — 답에 조건이 빠지기 쉬움(W052·R030)
- 다른 곳 참조: 근거 줄 본문(조문 머리 제외)에 '별표·별지·동표·전항·준용·제N조' — 보조 줄이 필요할 수 있음(W011·W050-2)
- 행 이름 없는 표 행: 근거가 '| |'로 시작 — 행 이름이 병합 칸에만 있음(P-012)
- 없음을 답함: 답이 '없음·않음·규정되어 있지' — 문서 전체를 봐야 확인됨
- 옛 정보 전제: 질문에 '예전·였다던데' — 답에 옛 판 표현이 섞이기 쉬움(R033)
- 서식 속 문장: 근거 줄이 [별지 서식] 안 — 서식은 규정 본문이 아니라 옛 문구·다른 규정 이름이 남아 있을 수 있음(S02, 2026-12-02 사람 지적)
- 이름·값이 따로 모인 표 행: 한 칸에 항목 이름 여러 개, 다른 칸에 값 여러 개 — 짝을 순서로 짐작해야 함(S30, 2026-12-03 사람 지적)
표시 없는 문항: 시드로 1/3을 뽑아 사람이 봄. 표본에서 고침·버림이 하나라도 나오면 그 묶음의 표시 없는 문항도 전부 사람이 봄.
사람이 안 본 문항은 출처에 'auto_only'(자동 검사만)를 남기고 결과를 따로 보고.
"""
from __future__ import annotations

import math
import random
import re

HEAD = re.compile(r"^제\s*\d+\s*조(의\s*\d+)?\s*\([^)]*\)")
FLAGS = {
    "단서·예외": re.compile(r"다만|단,|단서|다음 각 호|제외한다|제외하고|그러하지 아니"),
    "다른 곳 참조": re.compile(r"별표|별지|동표|전항|같은 표|준용|제\s*\d+\s*조[^(]"),
    "행 이름 없는 표 행": re.compile(r"^\|\s*\|"),
}
LIST_ITEM = re.compile(r"[○●◦▪·]")
NUM = re.compile(r"\d[\d,.]*")


def lumped_row(evidence: str) -> bool:
    """표 행인데 한 칸에 항목(○ 등) 3개 이상, 다른 칸에 숫자 3개 이상만 모여 있으면 True."""
    if not evidence.lstrip().startswith("|"):
        return False
    cells = [c.strip() for c in evidence.strip().strip("|").split("|")]
    names = any(len(LIST_ITEM.findall(c)) >= 3 for c in cells)
    nums = any(len(NUM.findall(c)) >= 3 and not re.search(r"[가-힣]", c) for c in cells)
    return names and nums


ABSENT = re.compile(r"없음|없다|않음|않는다|규정되어 있지")
STALE_Q = re.compile(r"예전|였다던데|이었다던데")
SAMPLE_FRACTION = 1 / 3


MARK = re.compile(r"^\[?\s*(별지|별표|부\s*칙)|^제\s*\d+\s*조(의\s*\d+)?\s*\(")


def section_of(lines: list[str], j: int) -> str:
    """j번째 줄이 속한 곳: 가장 가까운 앞쪽 표지(조문 머리·별표·별지·부칙)로 정함."""
    for i in range(j, -1, -1):
        m = MARK.match(lines[i])
        if m:
            h = lines[i]
            return "별지" if "별지" in h[:12] else "부칙" if re.match(r"^\[?\s*부\s*칙", h) else "별표" if "별표" in h[:12] else "조문"
    return "조문"


def flags(evidence: str, question: str, answer: str, section: str | None = None) -> list[str]:
    body = HEAD.sub("", evidence.strip())
    out = [k for k, p in FLAGS.items() if p.search(body)]
    if ABSENT.search(answer):
        out.append("없음을 답함")
    if STALE_Q.search(question):
        out.append("옛 정보 전제")
    if section == "별지":
        out.append("서식 속 문장")
    if lumped_row(evidence):
        out.append("이름·값이 따로 모인 표 행")
    return out


def split(keys_flags: dict[str, list[str]], seed: int) -> tuple[list[str], list[str], list[str]]:
    """(사람 필수, 표본, 자동 검사만) 키 목록."""
    must = sorted(k for k, f in keys_flags.items() if f)
    rest = sorted(k for k, f in keys_flags.items() if not f)
    rng = random.Random(seed)
    sample = sorted(rng.sample(rest, math.ceil(len(rest) * SAMPLE_FRACTION))) if rest else []
    auto = sorted(set(rest) - set(sample))
    return must, sample, auto
