# AGENTS.md — rag-eval-portfolio

이 저장소에서 일하는 모든 코딩 에이전트(Claude Code, Codex, Cursor, Gemini 등)가 따르는 규칙이다.
사람에게 묻지 않고 이 규칙을 바꾸지 않는다. 절차 상세는 `plan/WORKFLOW.md`(5절에서 링크).
**우선순위**: 이 파일 → `plan/WORKFLOW.md` → `.cursor/rules/rag-eval-workflow.mdc`. 서로 다르면 앞의 것을 따르고, 어긋난 곳을 이슈로 기록해 사람에게 알린다.
규칙의 강제값(검증 방법 이름·최소 항목 수 등)은 코드(`ragkit.verify`, `ragkit.plan`)가 실제로 적용한다. 코드와 문서가 다르면 코드대로 동작하되 이슈로 기록해 사람에게 알리고, 어느 쪽을 고칠지는 사람이 정한다.

## 1. 프로젝트 개요

- 목적: 한국어 사내 규정 문서(HWP·HWPX·PDF) RAG와 **자동 평가 파이프라인** 포트폴리오. 수치는 재현 가능해야 한다.
- 데이터: 국가법령정보센터 공공기관 규정·행정규칙 별표(57건). 재배포하지 않는다(원문과 원문 파생물은 커밋 금지).
- 도메인 용어(임의로 바꾸거나 다른 이름으로 부르지 않는다):
  - **Phase**: 계획 단계 P0~P5. 현재 Phase와 산출물·성공 기준은 `plan/state.json`이 원본.
  - **게이트**: 다음 Phase 진입 판정. 사람이 통과/보류/실패로 정하고 `state.json`의 `gates`에 남는다.
  - **증거(evidence)**: 성공 기준 측정값. `plan/evidence/<Phase>.json`.
  - **단위 작업**: `verify`·`gate`가 아닌 커밋 하나. **검증**: 단위 작업을 결과를 만든 경로와 다른 방법으로 확인한 기록(`V12` 등, `plan/verifications.jsonl`).
  - **요청(R-0xx)**: 사람이 채팅으로 한 요청의 대장 항목. **이슈(I-0xx)**: 드러난 문제의 대장 항목.
  - **체크포인트**: 한 사이클(단위 작업→검증→점검)의 끝에 찍는 태그 `cp-<Phase>-<번호>`.
  - **정답(gold)**: 사람이 대조해 확정한 정답 Markdown. **gold-v1** 30쪽(`data/gold/gold.lock.json`)과, HWPX 3쪽을 원본 표 구조로 바꾼 **gold-v2**(`data/gold/gold-v2.lock.json`, R-036). 측정은 둘 다 보고한다. "정답 세트"·"골드"를 섞어 쓰지 않는다.
  - **평가셋(evalset)**: 질문·정답 근거 묶음(`data/evalset/`). dev는 튜닝용, **test는 최종 1회만**.
  - **index_hash / run_hash**: 파싱·색인·실행 설정과 결과 코드 지문을 합친 해시. 결과 폴더 이름.

## 2. 기술 스택

- Python 3.12, 실행 환경은 저장소 `.venv` 하나(`make install`이 uv로 생성). 다른 가상환경·PATH 조작에 기대지 않는다.
- 파서: PyMuPDF(PDF), pyhwp hwp5html(HWP), 표준 라이브러리 XML(HWPX). 검증 전용 도구(pypdf 등)는 `dev` 선택 의존성.
- 저장소·검색: PostgreSQL + pgvector(Docker, p620 `127.0.0.1:5432`). 생성·임베딩: p620 Docker의 Ollama.
- 테스트: pytest. 계획·대장 도구: `src/ragkit/plan.py`·`verify.py`·`requests.py`·`issues.py`·`checkpoint.py`.

### 기기와 역할

| 기기 | 경로 | 역할 | git 권한 |
| --- | --- | --- | --- |
| 맥북 (개발) | `~/projects/rag-eval-portfolio` | 코드 수정, 테스트, 커밋, push | 읽기·쓰기 (`gh`, HTTPS) |
| p620 (실행 서버, Ubuntu, RTX 3090 24GB) | `~/projects/rag-eval-portfolio` | 색인·실험·데모 실행 | **읽기 전용** (배포 키) |

- 원격: `origin` = `github.com/woon-kil/rag-eval-portfolio` (private). 맥북 origin은 HTTPS, p620 origin은 SSH 별칭
  `git@github-rag-eval:woon-kil/rag-eval-portfolio.git`(`~/.ssh/config`의 `github-rag-eval` → 키 `~/.ssh/rag-eval-portfolio_deploy`). 맥북에서 `ssh p620`.
- 동기화는 이 방향만: **맥북** 수정 → `make test` 통과 → 커밋 → `git push` / **p620** `cd ~/projects/rag-eval-portfolio` → `git pull --ff-only`.
  p620에서 고칠 게 생기면 맥북에서 고쳐 push한 뒤 pull한다. p620 작업 트리에 커밋되지 않은 변경이 보이면 덮어쓰지 말고 사람에게 알린다.
- **p620에서 pull한 뒤에는 데모를 확인한다(P-020).** `curl -s 127.0.0.1:8770/api/health`의 `restart_needed`가 true면 새 코드가 데모에 아직 안 들어간 것이다. 다른 프로젝트의 GPU 사용을 확인한 뒤 `systemctl --user restart rag-demo`로 다시 띄우고, `/api/ask`로 질문 1개를 넣어 답이 나오는지 본다. 데모는 시작할 때 코드를 전부 읽어 두므로 재시작 전까지는 옛 코드로 정상 동작한다(12-03에는 이게 없어 pull 뒤 질문마다 오류가 났다).

### p620 실행 환경

- **Ollama는 Docker 컨테이너 `ollama`** (Compose 프로젝트 `/root/services/ollama`). 호스트에 `ollama` 명령이 없다:
  `docker exec ollama ollama ...` 또는 `make ollama-pull`, `make ollama-check`.
  - 업데이트는 사람이 한다: `cd /root/services/ollama && docker compose pull && docker compose up -d`
  - 남아 있는 systemd `ollama` 서비스는 비활성 흔적이다. 켜지 않는다.
  - open-webui와 hermes-bridge가 같은 Ollama를 쓴다. 실험·지연 측정 전 `make ollama-check`로 다른 모델이 올라가 있지 않은지 확인하고, 있으면 사람에게 알린다.
    측정 전에 `make ollama-check`(올라간 모델)뿐 아니라 ① `docker ps`(새로 켜진 다른 프로젝트 컨테이너) ② `docker logs --since 3h ollama`의 `/api/chat`·`/api/generate` 요청(다른 프로젝트가 쓰는 중인지)도 보고, 모델이 올라간 뒤 `ollama ps`의 PROCESSOR가 GPU인지 확인한다. CPU로 올라가면 측정을 멈추고 `keep_alive 0`으로 내린 뒤 사람에게 알린다(2026-12-03, Ollama 컨테이너가 GPU를 잃은 사례). Ollama 재시작은 사람이 한다(`docker restart ollama`).
- DB: 이 저장소 `docker-compose.yml`의 `rag-eval-portfolio-db-1`. Python: 시스템 venv에 pip가 없다. `make install`이 `~/.local/bin/uv`로 `.venv`를 만든다(측정용은 `make install EXTRAS=pdf,hwp,dev,ml,db,llm`).
- GPU는 RTX 3090 한 장(24GB), 서빙 중 예상 사용량 약 22.5GB로 빠듯하다. 테스트 뒤 모델을 내린다(`keep_alive 0`).

## 3. 명령어

```bash
make install / make doctor                       # .venv 생성 / 환경 점검(함수 단위 import 포함)
make test                                        # 단위 테스트 (커밋 전 필수)
make phase-status / make phase-check             # Phase·증거 현황 / 기준 상태 정합성 (커밋 전 필수)
make verify-status                               # 미검증 단위 작업 확인
make checkpoint                                  # 사이클 끝 점검 8개 → 태그
make issues / make requests                      # 대장 보기
make gate-review / make gate-decide VERDICT=… DECIDER=…   # 게이트 근거 / 사람 답 기록
python scripts/gold_review.py check [gold-v2]    # 정답 해시 확인(기본 gold-v1, gold-v2도 확인) — 파싱 측정 전 필수
make smoke                                       # DB·GPU 없이 평가 파이프라인 확인
make eval CONFIG=configs/exp_e0_baseline.yaml SPLIT=dev
make compare A=results/<run>_dev B=results/<run>_dev   # 확실한 하락이면 exit 1
make ollama-check / make gpu                     # p620: Ollama 상태 / VRAM
```

- 커밋 전에는 `make test`와 `make phase-check`를 모두 돌린다. 게이트 기록 커밋도 예외가 아니다.

## 4. 폴더 구조와 의존 방향

```
src/ragkit/          # 라이브러리. parsers/(형식별 파서·대체 체인), config(해시), quality(판정 계산),
                     #   retrieval·store·runner·metrics·compare(평가), plan·verify·requests·issues·checkpoint(작업 관리)
scripts/             # 일회성·배치 작업(수집, 코퍼스 파싱, 독립 검증 추출기, 정답 선정·대조)
tests/               # pytest. 실제 원문이 필요한 테스트는 파일이 없으면 skip
configs/             # base.yaml + exp_*.yaml(extends)
plan/                # state.json(원본)·PLAN.md(생성)·WORKFLOW.md·evidence/·대장(jsonl)과 생성 md
data/manifests/      # 수집 목록(커밋)      data/raw/ (원문, 커밋 금지)      data/parsed/<index_hash>/ (커밋 금지)
data/gold/           # 정답: 선정·규칙·해시·대조 결과만 커밋, md/·pages/·printed/ 본문은 커밋 금지
data/evalset/        # 평가셋(동결 후 수정 금지)      results/ (커밋 금지)
```

- `scripts/`는 `ragkit`을 가져다 쓴다. `src/ragkit/`은 `scripts/`를 가져다 쓰지 않는다.
- **독립 검증용 코드는 평가 대상 코드를 가져다 쓰지 않는다**(예: `verify_parse_coverage.py`는 파서 모듈 없이 원본을 직접 읽는다).
- 판정 수치 계산은 `ragkit.quality`, 결과 폴더 이름은 `ragkit.config`의 해시로만 만든다.

## 5. 작업 절차

에이전트의 기준 문서는 `plan/state.json`(원본)과 이를 렌더링한 `plan/PLAN.md`다(claude.ai 플랜 문서는 에이전트가 열 수 없어 판단 근거로 쓰지 않는다).
**사람은 판단만 한다**: 질문 하나에 답 한마디. 파일 수정·명령 실행·커밋·기록은 에이전트가 한다(사람 몫은 이 목록뿐: Ollama 업데이트, 비밀 값 입력, 한컴 뷰어로 HWP·HWPX를 PDF로 저장, 정답(gold) 대조 표시. 목록 밖의 일은 사람에게 부탁하지 않는다. 사람 몫을 늘리려면 이 목록을 바꾸는 규칙 변경으로 사람 승인을 받는다). **평가 문항은 Claude가 초안을 쓰고 사람은 검수만 한다**(맞음·고침·버림, 2026-12-02 사람 결정 R-148). 예외였던 P6 두 단계 문항도 2026-12-02부터 Claude 초안 + 사람 검수(R-149), 그 전에 사람이 쓴 문항은 그대로 둔다. 초안 문항은 출처를 표시하고 결과를 사람 작성 문항과 나눠 보고한다. **검수 나누기(P-016)**: 근거 줄에 단서·예외, 다른 곳 참조, 행 이름 없는 표 행이 있거나 근거가 [별지 서식] 안이거나 답이 '없음'을 말하거나 질문에 옛 정보 전제가 있는 문항(위험 표시, `scripts/review_triage.py`)은 사람이 모두 본다. 표시 없는 문항은 시드로 1/3을 뽑아 사람이 보고, 표본에서 고침·버림이 나오면 그 묶음 전체를 사람이 본다. 사람이 안 본 문항은 출처에 `auto_only`를 남겨 따로 보고한다.

1. **시작**: `make phase-status`(Claude Code는 세션 시작 시 자동). 요청이 현재 Phase 산출물 중 무엇인지 밝힌다. 해당 없거나 다음 Phase면 묻는다.
2. **요청 등록**: 작업 전에 `python -m ragkit.requests new --text … --interpretation …`.
3. **작업**: 결과를 보기 전에 규칙·기준을 먼저 코드나 문서로 고정한다. 측정값은 `plan/evidence/<Phase>.json`.
4. **단위 작업 커밋** (`[P1] feat|fix|data: …`, 커밋 전 `make test`·`make phase-check`).
5. **독립 검증**: 검증 기록의 검사 항목(`checks`의 각 원소) 2개 이상, 그중 하나 이상은 `회귀 테스트`가 아닌 방법(같은 방법을 두 항목에 써도 되지만 서로 다른 것을 확인해야 한다). `회귀 테스트`(기존 테스트 재실행)도 METHODS의 이름이며 그것만으로는 검증이 아니다. 방법 이름은 다른 구현 대조·원본 재계산·직접 관찰·다른 환경 재현·결함 주입·출처 재확인·별도 에이전트·사람 확인·회귀 테스트 중에서 그대로 기록(목록은 `ragkit.verify.METHODS`). `다른 환경 재현`은 다른 기기·OS·인터프리터에서 다시 실행한 것만 뜻한다.
   내 테스트 재실행만으로는 검증이 아니다. `plan/verifications.jsonl`에 기록하고 요청에 연결해 `[P1] verify: …`로 커밋.
6. **체크포인트**: `make checkpoint` → `cp-<Phase>-<번호>` 태그, p620 `git pull --ff-only`.
7. **보고**: 요청 ID·검증 방법과 결과·새 이슈 ID·체크포인트 태그를 함께 적는다. 남은 일은 하나만 제안한다.

- 문제가 드러나면 그 자리에서 이슈로 기록한다(`python -m ragkit.issues new …`). 검증 판정이 `수정 후 통과`·`실패`면 이슈 ID 필수.
- 다음 Phase는 `state.json`의 `gates`에 진입 통과 행이 있을 때만 시작한다. 판정은 사람이 하고, 에이전트는 `make gate-review`로 근거를 준비한다.
- **사람에게 묻는 질문·선택지·확인 화면(설문)은 각 답을 고르는 기준과 그 의미를 먼저 상세히 제시한다**(R-112). 답이 어디에 어떻게 쓰이는지, 답마다 해당하는 조건과 예시, 판단이 갈리는 경계 사례, '모름·애매'를 고를 때의 기준을 질문 앞이나 화면 위에 둔다. 확인 화면은 첫 방문에 기준을 펼쳐 보이고 각 항목에서 기준으로 돌아갈 수 있게 한다. 기준 없이 선택지 이름만 주지 않는다.
- **모든 작업은 확인·검증한 뒤에 완료로 보고한다**(R-113). 커밋하는 단위 작업은 위 4~5단계(검증 기록)로 강제된다. 커밋 밖의 결과물도 예외가 아니다: claude.ai에 게시한 페이지·사람 확인 화면, 플랜·블로그 같은 문서, 설정·대장·기억 변경, 데모 배포. 확인은 고친 원본이 아니라 **실제로 게시·적용된 상태**를 다시 읽거나 직접 돌려 보는 것이다(예: 확인 화면은 게시본을 다시 읽고 저장된 데이터가 불러와지는지까지 확인, I-072). 확인한 방법과 결과를 보고에 적고, 확인하지 못한 것은 '미확인'으로 적는다.
- **제안은 검증한 뒤 내놓는다**(R-117): 선택지·권장안을 사람에게 제시하기 전에 각 안의 전제·수치·실행 가능성을 실제 데이터·파일로 한 번 확인한다(예: '다음 순위 기관으로 교체'는 순위표에 남은 자격 기관이 있는지 먼저 확인). 가능하면 권장안을 표시하고, 권장안이 정말 나은지(다른 안과 비교한 근거, 실현 가능성)도 확인해 근거와 함께 적는다. 확인하지 못한 전제는 '미확인'으로 적는다.
- **읽는 사람이 바로 이해하게 쓴다**(R-131): 간결한 문장과 기호·굵은 글씨 표시는 그대로 쓴다. 대신 보고·문서·제안·확인 화면에서 ① 내부 용어(위임쌍, 덩어리, 분모·분자, seq, 게이트 등)는 처음 나올 때 쉬운 말로 풀고 ② 숫자에는 '그래서 무슨 뜻인지'를 붙이고(예: '27개, 기준 25 → 3개만 빠져도 미달') ③ 실제 예를 하나 들고 ④ 앞 대화·파일을 몰라도 읽히게 쓴다. 기준 예(사람이 직접 고쳐 준 표현): "문장에서 가리키는 규정을 봐야 내용이 확인되면 1번 '예', 그 규정을 선택" — 읽는 사람이 할 일을 한 문장 쉬운 말로 먼저 쓰고, 세부·예외는 그다음.
  강제(R-120): 선택지를 사람에게 묻기 전에 `plan/proposals.jsonl`에 제안 기록(P-0xx: 선택지마다 검증 1개 이상, 권장안이면 '권장 근거' 검증)을 남기고 질문 본문에 그 ID를 적는다. Claude Code 훅이 AskUserQuestion을, git 훅이 기록 형식을 검사한다(`make proposal-check`). claude.ai 대화처럼 훅이 없는 곳에서도 같은 기록을 먼저 남긴다.
- **플랜은 작성하거나 고친 뒤 반드시 검증을 돌리고 결과를 보고한다**(R-108). 수정한 쪽과 다른 검증자(별도 에이전트)가 CRITICAL·HIGH 0이 될 때까지 다시 본다. 검증 없이 플랜을 확정하거나 다음 단계로 넘어가지 않는다.
- 위 절차는 pre-commit 훅·Claude Code 훅·`make phase-check`·`make checkpoint`가 강제한다. 상세와 명령 형식: **`plan/WORKFLOW.md`**.

## 6. 코딩 규칙

- 함수는 한 가지 일. 외부 상태(state.json·git·대장·실제 원문)를 읽는 함수는 그 값을 인자로 주입받게 만든다.
- 파서는 실패해도 예외를 삼키지 않는다. 실패는 대체 파서 체인으로 넘기고, 어느 파서가 쓰였는지 결과에 남긴다.
- 결과에 영향을 주는 코드를 바꾸면 해시가 바뀌어야 한다(`code_fingerprint`). 결과 폴더를 손으로 고치지 않는다.
- 사람용 출력·문서·커밋 메시지는 한국어. 수치에는 무엇 대비 몇인지(분모)를 함께 적는다.
- 새 유틸을 만들기 전에 `src/ragkit/`과 `scripts/`에 비슷한 것이 있는지 먼저 찾는다.

## 7. 금지 사항

- ❌ 동결한 평가셋·정답(gold) 수정(언제든 금지). 바꿔야 하면 새 버전 파일·태그를 만들고 사람 승인을 받는다
- ❌ 판정 기준값을 그 기준으로 판정할 결과를 본 뒤 바꾸기(예외 없음). 기준 변경은 결과를 보기 전에 사람 승인으로만(`plan/WORKFLOW.md` '기준 변경'). 잠정 기준(P3 지연)은 기준에 적힌 시점(P1 끝)에 사람이 확정한다
- ❌ 테스트를 통과시키려고 기대값을 바꾸기(바꿔야 하면 이유를 먼저 말하고 승인받기)
- ❌ test split 실행(사람 승인 후 최종 1회, `make test-allow`로만)
- ❌ 독립 검증 없이 다음 단위 작업 시작, `git commit --no-verify`로 훅 우회
- ❌ 사람이 답하지 않았는데 `gate-decide`·`test-allow` 실행, 결정자 칸에 사람이 하지 않은 말 적기
- ❌ `plan/PLAN.md` 직접 수정(`state.json` 수정 후 `make plan-render`)
- ❌ p620에서 코드 수정
- ❌ 병합 커밋·강제 push·`--ff-only` 아닌 pull, `git config` 변경, 기록을 지우는 git 명령(`reset --hard`·`rebase`·`branch -D`·태그 삭제 등). `make install-hooks`(훅 파일 복사)는 허용
- ❌ Ollama 설치 스크립트 실행(호스트에 두 번째 Ollama가 생겨 11434 포트 충돌)
- ❌ `.env` 커밋·출력(`POSTGRES_PASSWORD`, `OPENAI_API_KEY` 등). 새 비밀 값은 `.env.example`에 키 이름만
- ❌ 원문과 원문 파생물(`data/raw`, `data/parsed`, `data/gold/md` 등) 커밋, `results/` 커밋. 증거·대장 파일 안의 원문 발췌(문장 인용)도 포함한다 — 발췌가 필요한 전체본은 `data/v2/work/` 같은 커밋 금지 경로에 두고 커밋본엔 ID·위치만. git 훅이 코퍼스 원문과 공백 뺀 30자 이상 그대로 겹치는 추가 줄을 막는다(`ragkit.verify.source_text_block`, I-073). v1 기존 파일(`data/evalset/`, `plan/evidence/P3_*`)은 예외 목록이며 저장소 공개 전 이력 정리 대상.
- ❌ 사람 승인 없이 외부 파일 다운로드(새 원문 수집 포함). 예외: 승인된 수집 목록(`data/manifests/lawgo.csv`)의 재다운로드, `make ollama-pull`로 `configs/`에 고정된 모델 받기
- ❌ 요청 범위 밖 "김에" 하는 수정
- ❌ 의존성을 `pyproject.toml` 밖에서 설치. 새 의존성은 승인 없이 선택 의존성 그룹에 넣을 수 있으며(검증 전용 도구는 `dev`), 보고에 반드시 적는다

## 8. 테스트·실험 규칙

- 버그 수정은 버그를 재현하는 테스트를 먼저 추가하고, **고치기 전 코드에서 실패하는 것**을 확인한다(검증 기록의 결함 주입).
- 테스트는 저장소의 현재 진행 상태(state.json·git·verifications·issues)를 읽지 않는다. 고정값을 주입한다.
- 실제 원문이 필요한 통합 테스트는 원문이 없는 기기에서 skip한다.
- 실험 설정은 `configs/exp_*.yaml`에 `extends: base.yaml`로 만들고 **한 번에 하나만** 바꾼다.
- 생성 모델은 태그가 아니라 `generation.digest`로 고정한다. `num_ctx` 8192, `temperature` 0, `think: false`. 러너가 재현성 경고를 내면 결과로 쓰지 않는다.
- 판정 기준(결과를 본 뒤 바꾸지 않음, 계산은 `ragkit.quality`):
  - P1 파싱: 표 TEDS 평균 ≥ 0.85, 숫자 토큰 정확 일치 ≥ 98%, 텍스트 유사도 ≥ 0.95, 형식별 판정. 정답은 gold-v1과 gold-v2를 둘 다 보고(R-036). gold-v2는 v1 결과를 본 뒤 HWPX 3쪽을 바꾼 사후 정답이므로 판정 문구에 그 사실을 남긴다(V35)
  - P2 채점: 채점 LLM과 사람의 Cohen's κ ≥ 0.6(50건, 오답 의심 절반), 정답 판정(is_hit)과 사람의 κ ≥ 0.8(50쌍). 단순 일치율은 쓰지 않는다
  - P3 지연(2026-11-26 확정, R-056): 검색+리랭크 p95 ≤ 500ms, 전체 응답 p95 ≤ 6초(예열 후, 동시 1). P1 실측: 약 115ms·약 3.5초(plan/evidence/P1_latency.md)
- 결과 요약은 플랜 문서와 `plan/evidence/`에 기록한다.
- **유료 API(채점 LLM 등)는 실행 전에 예상 비용을 먼저 보이고 사람 승인을 받는다**(R-050). 비용표에는 모델, 단가와 출처·확인일, 호출 수, 호출당 입력·출력 토큰 가정(추론 토큰 포함), 배치 여부, 합계, 상한을 적는다. 실행 코드는 누적 비용이 승인한 상한에 닿기 전에 멈춘다. 실행 뒤 실제 사용량을 예상과 비교해 `plan/evidence/`에 남긴다. 승인 없이 돌린 유료 호출 결과는 쓰지 않는다.

## 9. Git 규칙

- 혼자 쓰는 저장소라 main에 직접 커밋한다. 대신 훅·검증·체크포인트가 커밋마다 품질을 강제한다(브랜치 규칙은 쓰지 않는다).
- 커밋 제목: `[<Phase>] <type>: <무엇을 왜>`, type은 `feat`·`fix`·`data`·`docs`·`verify`·`gate`.
  예: `[P1] fix: HWPX 표를 칸 위치·병합 정보로 격자화(I-016, R-031)`. 관련 이슈·요청 ID를 괄호로.
- 하나의 커밋 = 하나의 논리적 변경. 검증 커밋은 덮는 단위 작업 sha를 제목에 적는다(대장만 고치는 커밋은 `[Pn] verify: 대장 갱신 …`).
  검증 중 찾은 결함의 수정 코드는 그 검증 커밋에 함께 넣고, 검증 기록에 고친 뒤 다시 확인한 결과를 남긴다(`수정 후 통과`).
- 태그: 체크포인트 `cp-<Phase>-NNN`, 데이터 동결 `gold-v1` 같은 버전 태그. 태그는 지우거나 옮기지 않는다.

## 10. 확신이 없을 때

- 모르면 추측하지 말고 묻는다. 질문은 한 번에 하나, 답하기 쉬운 선택지로, 근거는 질문 위에 짧게. 선택지 UI가 있으면 쓴다.
- 해석이 여럿이면 2~3개를 제시하고 고르게 한다. 권장안이 있으면 맨 앞에 두고 이유를 한 줄로.
- 도구·라이브러리 동작이 확실하지 않으면 실제로 돌려 보고 확인한 뒤 쓴다. 확인하지 못한 것은 보고에 "미확인"으로 적는다.

## 11. 실수 기록 (규칙이 바뀐 것만, 전체는 `plan/ISSUES.md`)

이슈 때문에 규칙·코드 검사를 바꿨으면 같은 커밋에서 이 절에 "이슈 ID 무엇이 잘못됨 → 바뀐 규칙(절)" 한 줄을 추가한다. 이 절은 매번 읽는 교훈 요약이고, 사건 전체는 대장에만 둔다(R-114).

- I-001·I-008·I-019 테스트가 실제 진행 상태를 읽어 세 번 깨짐 → 6·8절 "외부 상태는 주입" 규칙
- I-007 Claude Code 훅·`.git/hooks`가 실제로 발동하지 않음 → 저장소 `.githooks/pre-commit`을 전역 래퍼가 위임 실행
- I-013 코드가 바뀌어도 `index_hash`가 그대로 → 결과 코드 지문을 해시에 포함
- I-018·I-020·I-021 임시 가상환경·누락 의존성으로 기기마다 결과가 다름 → `.venv` 하나, `make doctor`
- I-022 훅이 커밋되지 않은 작업 파일의 검증 기록을 믿음 → 커밋된 기록만 근거
- I-023·I-024 요청을 바꿔 적거나 빠뜨림, 대장 갱신이 막혀 교착 → 요청 원문 그대로 등록, 대장류만 고치는 커밋 허용
- 2026-11-26 게이트 커밋에서 테스트를 빼먹어 실패 7건을 놓침 → 3절 "게이트 커밋도 `make test`"
- 2026-11-26 검증 코드(정규식 추출기)의 결함을 파서 결함으로 오인할 뻔함 → 검증기 결과도 원문으로 한 번 더 확인
- I-071 AGENTS.md에 규칙을 넣고 Cursor 요약(mdc)은 안 고침 → 규칙은 두 파일을 같은 커밋에서 수정
- I-072 확인 화면 수정을 템플릿에만 하고 게시본은 다시 안 봄 → 5절 R-113 "커밋 밖 결과물도 실제 게시·적용 상태를 확인한 뒤 완료 보고"
- I-073 P5 증거 파일에 원문 발췌(context)를 넣은 채 커밋·push → 7절: 발췌도 커밋 금지, git 훅이 원문 30자 일치 줄을 막음
- I-077 v2 수집에서 '개정이유 및 신구대조표' 첨부가 코퍼스 문서로 들어감(옛 판 조문) → `indexer.corpus_rows`가 신구대조·개정이유 첨부를 코퍼스에서 거부, 개정 추적 원천은 `data/manifests/revision_sources.csv`; 파일 이름에 안 드러나는 신구대조표(본문 속 '현 행 | 개 정' 표)는 `parser.drop_revision_tables`로 제거. I-078 문서 단위로만 보고 '전문 없음'이라 판단 → 판(seq) 단위로 같은 판 다른 코퍼스 문서부터 확인
- I-070 pyhwp가 깨진 UTF-16 글자 하나로 문서 전체를 버림 → v2e부터 파서 체인 끝에 'hwp5txt-lenient'(그 글자만 대체)

## 12. 참고 문서

- 사람용 플랜(계획 서술·검증 이력): https://claude.ai/artifact/5HFWTkCRamKYrfczCy9cwv — 에이전트용 기준은 `plan/state.json`·`plan/PLAN.md`, 동기화 버전은 `source_doc.synced_rev`.
  플랜 문서는 claude.ai에 접근할 수 있는 에이전트(claude.ai의 Claude)가 고치고 같은 작업에서 `python -m ragkit.checkpoint doc-edit --rev N --what …`로 남긴다.
  claude.ai에 접근할 수 없는 에이전트는 저장소 기록(`state.json` 등)까지만 하고, 보고에 "플랜 문서 반영 필요: …"를 적는다(`synced_rev`는 바꾸지 않는다). 다음 claude.ai 세션이 반영한다.
  설계 결정(모델, 판정 기준, Phase 범위)을 바꾸면 `state.json`과 이 파일(8절 기준값)을 같은 커밋에서 갱신하고, 플랜 문서는 위 경로로 갱신한다(접근 불가 에이전트는 '플랜 문서 반영 필요' 보고).
- 절차 상세: `plan/WORKFLOW.md` · 증거·검증 기록 형식: `plan/evidence/README.md` · 정답 작성 규칙: `data/gold/CONVENTIONS.md`
- 대장: `plan/REQUESTS.md`(요청), `plan/ISSUES.md`(이슈), `plan/verifications.jsonl`(검증) — md는 생성 파일
- 에이전트 지침 파일: `AGENTS.md`(이 파일, 원본) · `CLAUDE.md`(`@AGENTS.md`로 불러옴) ·
  `.cursor/rules/rag-eval-workflow.mdc`(Cursor용 요약, `alwaysApply: true`). 이 파일을 바꾸면 Cursor 요약도 함께 고친다.
