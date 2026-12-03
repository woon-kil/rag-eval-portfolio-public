# 작업 절차 상세: rag-eval-portfolio

`AGENTS.md` 5절(작업 절차)의 상세다. AGENTS.md와 다르면 AGENTS.md를 따르고, 어긋난 곳을 이슈로 기록해 사람에게 알린다.
규칙을 바꾸면 `.cursor/rules/rag-eval-workflow.mdc` 요약도 함께 고친다.

## 작업 워크플로우 (기준 문서 기반)

에이전트의 기준 문서는 `plan/state.json`(원본)과 이를 렌더링한 `plan/PLAN.md`다.
claude.ai 플랜 문서는 로그인이 필요해 에이전트가 열 수 없으므로, 판단 근거로 쓰지 않는다.

**원칙: 사람은 판단만 한다.** 사람에게는 채팅으로 질문 하나를 하고 답 한마디를 받는다.
파일 수정, 명령 실행, 커밋·푸시, 플랜 문서 기록은 모두 에이전트가 한다(플랜 문서는 claude.ai에 접근할 수 있는 에이전트만, 나머지는 AGENTS.md 12절). 사람에게 명령 실행이나 파일 편집을 부탁하지 않는다
(예외: AGENTS.md 5절이 사람 몫으로 정한 것뿐).

| 단계 | 에이전트가 하는 일 | 사람이 하는 일 |
| --- | --- | --- |
| 시작 | `make phase-status`로 Phase·산출물·증거 충족 수 확인(Claude Code는 세션 시작 시 자동) | 없음 |
| 범위 확인 | 요청이 현재 Phase 산출물 중 무엇인지 밝힌다. 해당 없거나 다음 Phase 작업이면 질문한다 | 진행/보류 답 |
| 작업·측정 | 산출물을 만들고 성공 기준 측정값을 `plan/evidence/<Phase>.json`에 남긴다(형식: `plan/evidence/README.md`). 커밋 제목 앞에 현재 Phase(`[P1]` 등) | 없음 |
| 판정 요청 | 증거가 모두 충족되면 `make gate-review` 출력을 그대로 보여주고 마지막 줄 질문을 한다. 선택지 UI(AskUserQuestion)가 있으면 통과/보류/실패 선택지로 묻는다 | 통과/보류/실패 중 하나(통과인데 미충족이 있으면 이유 한 줄) |
| 기록 | 답을 받으면 `make gate-decide VERDICT=… DECIDER='사용자("답", 날짜 시각 채팅)' [REASON=…]` → 커밋 `[<현재 Phase>] gate: <다음 Phase> 진입 통과`(예: `[P0] gate: P1 진입 통과`) → 푸시 → 플랜 문서 'Phase 게이트 기록' 표에 같은 행 추가(접근 불가 에이전트는 보고에 '플랜 문서 반영 필요') → `make checkpoint` | 없음 |
| test split | P4에서 test 1회 실행 승인을 묻고, 승인되면 `make test-allow DECIDER=…` | 예/아니오 |
| 기준 변경 | 그 기준으로 판정할 결과를 보기 전에만. 변경안과 이유를 제시한다. 승인되면 `state.json` → AGENTS.md 8절 기준값·Cursor 요약 → `make plan-render` → `make phase-check` → 커밋. 플랜 문서는 claude.ai 접근 에이전트가 고치고 `synced_rev` 갱신·doc-edit 기록, 접근 불가 에이전트는 `synced_rev`를 두고 보고에 '플랜 문서 반영 필요' | 승인/거절 |

- 질문은 한 번에 하나, 답하기 쉬운 선택지로. 판단에 필요한 근거는 질문 위에 짧게 붙인다.
- `make gate-decide`는 검사에 실패하면 `state.json`과 `PLAN.md`를 원래대로 되돌린다. 거부(exit 2) 메시지는 사람에게 그대로 전달하고 다시 묻는다.
- 사람이 답하지 않은 상태로는 `gate-decide`·`test-allow`를 실행하지 않는다. 결정자 칸에는 사람이 한 말과 시각을 그대로 적는다.
- `make phase-check`가 실패하면 다른 작업보다 먼저 고친다. `plan/PLAN.md`는 직접 고치지 않는다.
- 테스트는 저장소의 현재 진행 상태(state.json·git·verifications·issues)를 읽지 않게 쓴다. 그런 상태를 읽는 함수는 인자로 주입받게 만들고, 테스트는 고정값을 넘긴다(I-001·I-008·I-019에서 세 번 재발).
- 실행 환경은 저장소의 `.venv` 하나다(`make install`로 생성, `make doctor`로 점검). Makefile 명령은 `.venv`가 있으면 자동으로 그것을 쓴다. `/tmp` 임시 가상환경이나 PATH 조작에 기대지 않는다(I-018). 검증 전용 도구(pypdf 등)도 `dev` 선택 의존성에 넣는다.
- 커밋 전에는 `make test`와 `make phase-check`를 모두 돌린다. 게이트 기록 커밋도 예외가 아니다(2026-11-26 게이트 커밋 때 테스트를 빼먹어 실패 7건을 놓친 적이 있다).

## 단위 작업 검증 (다음 단위 작업으로 넘어가는 근거)

단위 작업 하나 = Phase가 붙은 커밋 하나(`[P1] feat: …`). 커밋한 뒤에는 **다음 단위 작업을 시작하기 전에** 독립된 방법으로 검증한다.

1. 단위 작업을 커밋한다(커밋 전 `make test`, `make phase-check`).
2. 결과를 만든 경로와 **다른 경로**로 확인한다: 다른 구현 대조, 원본 재계산, 직접 관찰(출력·렌더링), 다른 환경 재현,
   결함 주입, 출처 재확인, 별도 에이전트, 사람 확인, 회귀 테스트(기록에는 이 이름 그대로, 목록은 `ragkit.verify.METHODS`).
   검사 항목(검증 기록 `checks`의 각 원소)은 2개 이상, 그중 하나 이상은 회귀 테스트가 아닌 방법이어야 한다(`ragkit.verify`가 강제). 내가 쓴 테스트를 다시 돌리는 것만으로는 검증이 아니다.
3. 결과를 `plan/verifications.jsonl`에 기록한다(형식: `plan/evidence/README.md`의 '검증 기록').
   결함을 찾으면 고치고 다시 확인한 뒤 `수정 후 통과`로 남긴다. 고친 코드와 기록은 `[P1] verify: …` 커밋 하나로.
4. `make verify-status`가 "미검증 없음"일 때만 다음 단위 작업을 시작한다.

강제 장치:
- git `pre-commit` 훅(`.githooks/pre-commit`): 어떤 도구로 커밋하든, 미검증 단위 작업이 있는데 검증 기록 없이 커밋하면 거부. `--no-verify`로 우회하지 않는다.
  맥북은 전역 `core.hooksPath` 래퍼가 이 파일을 위임 실행한다. 래퍼가 없는 기기는 `make install-hooks`.
- Claude Code PreToolUse 훅(`.claude/settings.json`): 이 저장소에서 연 Claude Code 세션에서 같은 검사를 커밋 명령 전에 한다.
- `make phase-check`: 미검증 단위 작업이 2개 이상이면 실패(훅이 우회된 경우의 최종 방어선). 게이트 통과도 미검증이 있으면 거부.
  규칙은 미검증 0일 때만 다음 작업이다. 미검증 1개는 '검증 커밋 직전' 상태로만 허용되며, 그 상태에서 다른 단위 작업을 커밋하지 않는다.
검증 결과는 사람에게 보고할 때 "무엇을, 어떤 독립 방법으로, 결과가 어땠는지"를 함께 적는다.

## 요청 대장 (사람의 요청 추적)

사람의 요청 원문은 채팅에만 있다. 요청을 받으면 **작업 전에** 대장에 남긴다.

- 새 요청: `python -m ragkit.requests new --text "요청 원문(짧게 그대로)" --interpretation "무엇으로 이해했는지" --kind 플랜|구현|워크플로우|검증|데이터|환경|질문`
- 작업 커밋이 생기면 검증 커밋에서 `python -m ragkit.requests update R-0xx --add-commit <sha> --add-output <경로> --add-verification V9`,
  끝나면 `--status 완료`. 보류·취소는 `--note`로 이유. 질문에 답만 한 것은 kind 질문.
- 강제: 검증 커밋은 덮는 단위 작업이 요청 대장에 연결돼 있어야 커밋된다(pre-commit). 체크포인트도 한 번 더 확인한다.
  사이클이 끝난 뒤에도 대장류(requests·issues·verifications·doc_edits·evidence/api_spend와 생성 md)만 고치는 커밋은 체크포인트 없이 허용된다. 제목은 `[Pn] verify: 대장 갱신 …`. 이 커밋 뒤에는 다음 단위 작업 전에 `make checkpoint`를 다시 찍는다.
  phase-check가 형식('완료'는 반영 위치·검증 필수)과 REQUESTS.md 동기화를 검사한다.
- 사람에게 보고할 때 요청 ID를 함께 적는다.

## 체크포인트 (사이클의 끝)

한 사이클 = 단위 작업 커밋 → 검증 커밋 → `make checkpoint`. 체크포인트를 찍어야 다음 커밋이 된다.

- `make checkpoint`가 8개 점검(커밋 안 된 변경 없음, 테스트 전체, phase-check, 미검증 0, 원격 동기화, 플랜 문서 동기화 기준, 환경 점검, 작업-요청 연결)을
  모두 통과하면 태그 `cp-<Phase>-<번호>`를 HEAD에 찍고 원격에 올린다. 태그 메시지에 점검 결과가 남고, 되돌아갈 지점이 된다.
  그다음 p620에서 `git pull --ff-only`로 맞춘다.
- 강제: 검증까지 끝났는데 체크포인트가 없으면 pre-commit 훅이 다음 커밋을 거부한다. 게이트 기록 커밋 뒤에도 체크포인트를 찍는다.
- `verify`·`gate`가 아닌 커밋은 제목에 Phase 접두가 없어도 단위 작업으로 본다(검증을 피할 수 없다).
- 플랜 문서(claude.ai)를 고치면 바로 `python -m ragkit.checkpoint doc-edit --rev <고친 뒤 rev> --what …`로 남긴다.
  기록된 rev가 `state.json` synced_rev보다 크면 체크포인트가 거부된다(문서를 읽을 수 없어 대신 남기는 기록이라, 기록하지 않은 수정은 잡지 못한다).
- 사람에게 보고할 때 마지막 체크포인트 태그를 함께 적는다.

## 이슈 자동 문서화

문제가 드러나면 **그 자리에서** 이슈 대장에 기록한다. 원본은 `plan/issues.jsonl`, 사람용은 생성되는 `plan/ISSUES.md`.

기록해야 하는 경우(작업 중·검증 중 모두):
- 예상과 다르게 실패한 테스트·명령·파싱(단순 오타 재실행은 제외)
- 틀린 것으로 드러난 가정(파일 구조, 도구 동작, 환경 설정 등)
- 데이터 이상(중복, 내용 없는 파일, 출처 오류)
- 이미 보고·기록한 주장의 정정
- 환경 문제(도구 미설치, 훅 미발동, 기기 간 차이)
- 코드 검토로 발견했지만 아직 실측하지 않은 결함 의심(제목에 '(의심)')

기록 방법: `python -m ragkit.issues new --title … --kind 결함|데이터 품질|환경|주장 정정|프로세스|설계 한계 --severity 높음|중간|낮음 --symptom … --cause … --impact … --found-in …`
해결하면 `python -m ragkit.issues resolve I-012 --resolution "커밋: 무엇을 고쳤는지"`. ISSUES.md는 자동 갱신된다.

강제 장치:
- 검증 기록 판정이 `수정 후 통과`·`실패`면 `issues`에 이슈 ID가 있어야 한다(없으면 pre-commit 훅이 커밋 거부).
- 열림·높음 이슈가 있으면 게이트 통과 거부. 사람이 감수하기로 하면 `--status 보류`와 이유를 기록.
- 세션 시작 상태에 열린 이슈 수 표시, `make phase-check`가 대장 형식과 ISSUES.md 동기화를 검사.
- 사람에게 보고할 때 새로 기록한 이슈 ID를 함께 적는다.

## Phase 게이트 (다음 단계로 넘어가는 근거)

- 다음 Phase는 `plan/state.json`의 `gates`(플랜 문서 'Phase 게이트 기록'과 같은 내용)에 그 Phase의 **진입 통과** 행이 있을 때만 시작한다.
  대화 내용이나 에이전트의 판단만으로 시작하지 않는다.
- 게이트 판정은 사람이 한다. 에이전트는 진입 조건과 이전 Phase의 판정 기준을 점검해 근거를 준비하고,
  결과를 사람에게 보고한다. 사람이 확정하면 결정자·날짜·근거·남은 조건을 표에 기록한다.
- 성공 기준과 실패 하한 사이 구간은 Phase 기준에 적힌 재시도 절차를 한 번만 따른다.
- `make phase-check`는 진입 게이트 없이 `current_phase`를 바꾼 경우를 오류로 잡는다. test split은 `test_split.allowed`가 true일 때만 러너가 실행한다.

## 유료 API 사용 (R-050)

- 채점 LLM 등 유료 API 호출은 실행 전에 예상 비용표를 사용자에게 제시하고, 승인 문구를 요청 대장(`python -m ragkit.requests`)에 남긴 뒤 실행한다.
- 비용표 항목: 모델·단가(출처·확인일)·호출 수·호출당 입력/출력 토큰 가정(추론 토큰 포함)·배치 여부·합계·상한(보통 추정의 1.5~2배).
- 실행 코드는 호출마다 실제 사용 토큰으로 누적 비용을 계산하고, 상한에 닿기 전에 멈춘다.
- 실행 뒤 예상과 실제(토큰·비용)를 `plan/evidence/`에 기록한다. 실제가 예상의 1.5배를 넘으면 원인을 이슈로 남긴다.
