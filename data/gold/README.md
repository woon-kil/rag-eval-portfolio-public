# 정답 Markdown 세트(P1)

- 선정 규칙·결과: `selection.json`(scripts/gold_select.py, 시드 20261126). 규칙은 정답을 보기 전에 고정했다.
- 원문 파생물(`to_print/`, `printed/`, `pages/`, 정답 `.md`)은 재배포하지 않으므로 커밋하지 않는다. 동결 시 sha256만 커밋한다.
- 정답 초안은 평가 대상 파서 출력이 아니라 쪽 이미지에서 작성하고, 사람이 이미지와 대조해 맞음/틀림을 표시한다.

## 사람 작업: HWP·HWPX를 PDF로 저장
1. `to_print/`의 파일을 한컴오피스 HWP Viewer로 연다.
2. 파일 > 인쇄(⌘P) > 왼쪽 아래 PDF > PDF로 저장.
3. 파일 이름은 원래 이름에서 확장자만 `.pdf`로 바꿔 `printed/`에 저장한다.
