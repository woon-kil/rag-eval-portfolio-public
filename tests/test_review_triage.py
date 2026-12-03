"""P-016 검수 나누기: 위험 표시."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import review_triage as RT  # noqa: E402


def test_lumped_row_flagged():
    ev = "| 규 정 | 기본규정 | ○ 가규정 ○ 나규정 ○ 다규정 ○ 라규정 | 201 202 203 204 |  |"
    assert "이름·값이 따로 모인 표 행" in RT.flags(ev, "다규정 번호는?", "203입니다.")


def test_normal_rows_not_lumped():
    assert not RT.lumped_row("|  |  | 월12,345원 | 가자격 |")
    assert not RT.lumped_row("| 가수당 | ▪ 월 99,000원 | ※ 나급은 제외 |")
    assert not RT.lumped_row("제5조(임용) ○ 가 ○ 나 ○ 다 1 2 3")          # 표 행이 아님
    assert not RT.lumped_row("| ○ 가 ○ 나 ○ 다 | 1호 2호 3호 |")          # 값 칸에 한글이 섞이면 짝이 칸 안에 있음
