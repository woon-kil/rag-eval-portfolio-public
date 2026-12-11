VENV ?= .venv
# 프로젝트 가상환경이 있으면 그것을 쓴다(I-018: /tmp 임시 venv 의존 제거). 없으면 make install로 만든다.
PY ?= $(if $(wildcard $(VENV)/bin/python),$(VENV)/bin/python,python3)
UV ?= $(firstword $(wildcard $(HOME)/.local/bin/uv) $(shell command -v uv 2>/dev/null))
EXTRAS ?= pdf,hwp,dev
# 기기마다 다른 Python이 잡히지 않게 고정(검증 V6: uv가 P620에서 3.11을 골랐음). 값 뒤에 주석을 두지 않는다(공백이 값에 붙음).
PYVER ?= 3.12
# 기본값 = 최종 설정 E4(P4 재현: README의 make eval)
CONFIG ?= configs/exp_e4_rerank.yaml
SPLIT ?= dev
# P620의 Ollama는 Docker 컨테이너로 운영 중: 호스트에 ollama 명령이 없다
OLLAMA ?= docker exec ollama ollama
export PYTHONPATH := src
export VERDICT DECIDER REASON   # 따옴표가 든 값도 그대로 전달

.PHONY: corpus-v2 evalset-v1 evalset-v2 evalset-v3 proposal-check install install-locked doctor test smoke corpus index eval demo compare ci db-up db-down ollama-pull ollama-check gpu phase-status phase-check plan-render gate-review gate-decide test-allow test-revoke verify-status install-hooks issues issues-render checkpoint checkpoint-status requests requests-render

install:            ## .venv 생성 + 의존성 설치(EXTRAS 기본 pdf,hwp,dev. P620 측정용은 EXTRAS=pdf,hwp,dev,ml,db,llm)
	@# uv가 있으면 uv로(맥북·P620 공통). 없으면 python3 -m venv. 실패하면 반쪽 .venv를 지운다(I-021).
	@if [ ! -x $(VENV)/bin/python ]; then \
	  if [ -n "$(UV)" ]; then $(UV) venv -q --clear --python $(PYVER) $(VENV); \
	  else python$(PYVER) -m venv $(VENV) || { rm -rf $(VENV); echo "venv 생성 실패: python3-venv 또는 uv 필요"; exit 1; }; fi; fi
	@if $(VENV)/bin/python -m pip --version >/dev/null 2>&1; then \
	  $(VENV)/bin/python -m pip install -q -e '.[$(EXTRAS)]'; \
	else $(UV) pip install -q --python $(VENV)/bin/python -e '.[$(EXTRAS)]'; fi
	@$(VENV)/bin/python -m ragkit.doctor

install-locked:     ## 재현용(Linux x86_64·Python 3.12): 측정에 쓴 버전 그대로 설치(requirements-lock-linux.txt, I-061)
	@if [ ! -x $(VENV)/bin/python ]; then \
	  if [ -n "$(UV)" ]; then $(UV) venv -q --clear --python $(PYVER) $(VENV); \
	  else python$(PYVER) -m venv $(VENV) || { rm -rf $(VENV); echo "venv 생성 실패: python3-venv 또는 uv 필요"; exit 1; }; fi; fi
	@if [ -n "$(UV)" ]; then $(UV) pip install -q --python $(VENV)/bin/python -r requirements-lock-linux.txt && \
	  $(UV) pip install -q --python $(VENV)/bin/python --no-deps -e .; \
	else $(VENV)/bin/python -m pip install -q -r requirements-lock-linux.txt && $(VENV)/bin/python -m pip install -q --no-deps -e .; fi
	@$(VENV)/bin/python -m ragkit.doctor

doctor:             ## 실행 환경 점검(필수 모듈·명령·버전). 빠진 것이 있으면 exit 1
	$(PY) -m ragkit.doctor

phase-status:       ## 기준 문서(plan/state.json): 현재 Phase, 진입 근거, 산출물, 성공 기준
	$(PY) -m ragkit.plan status

phase-check:        ## 기준 상태 정합성 + PLAN.md 동기화 검사 (실패 시 exit 1)
	$(PY) -m ragkit.plan check

plan-render:        ## state.json으로 plan/PLAN.md 생성 (PLAN.md는 직접 고치지 않음)
	$(PY) -m ragkit.plan render

install-hooks:      ## 전역 hooksPath 래퍼가 없는 기기에서만: .githooks/pre-commit을 .git/hooks로 복사
	@if git config --get core.hooksPath >/dev/null; then echo "core.hooksPath=$$(git config --get core.hooksPath) 사용 중: 래퍼가 .githooks/pre-commit을 위임하는지 확인"; else cp .githooks/pre-commit .git/hooks/pre-commit && chmod +x .git/hooks/pre-commit && echo 설치됨; fi

requests:           ## 진행 중인 요청 (전체: plan/REQUESTS.md)
	$(PY) -m ragkit.requests list --open

requests-render:    ## requests.jsonl로 plan/REQUESTS.md 생성
	$(PY) -m ragkit.requests render

checkpoint:         ## 사이클 끝 체크포인트: 8개 점검 통과 시 태그 cp-<Phase>-<번호>를 찍고 원격에 올림
	$(PY) -m ragkit.checkpoint

checkpoint-status:  ## 직전 체크포인트와 이후 커밋 수
	$(PY) -m ragkit.checkpoint status

issues:             ## 열린 이슈 목록 (전체: plan/ISSUES.md)
	$(PY) -m ragkit.issues list --open

issues-render:      ## issues.jsonl로 plan/ISSUES.md 생성
	$(PY) -m ragkit.issues render

verify-status:      ## 미검증 단위 작업 확인 (다음 단위 작업 전에 0건이어야 함)
	$(PY) -m ragkit.plan verify-status

gate-review:        ## 다음 게이트 판정 자료 + 사람에게 물을 질문 한 줄
	$(PY) -m ragkit.plan review

gate-decide:        ## 사람의 답 기록: make gate-decide VERDICT=통과 DECIDER='사용자("통과", 날짜 시각)' [REASON=...]
	$(PY) -m ragkit.plan decide --verdict "$$VERDICT" --decider "$$DECIDER" --reason "$$REASON"

test-allow:         ## P4에서 사람 승인 후 test split 1회 허가: make test-allow DECIDER=...
	$(PY) -m ragkit.plan allow-test --decider "$$DECIDER"

test-revoke:        ## test 1회 실행 뒤 허가 끄기(승인 기록은 history로): make test-revoke DECIDER=...
	$(PY) -m ragkit.plan revoke-test --decider "$$DECIDER"

test:               ## 단위 테스트
	$(PY) -m pytest -q

smoke:              ## DB·GPU 없이 평가 파이프라인 확인
	$(PY) -m ragkit.runner --config configs/exp_00_smoke.yaml --split dev

corpus:             ## 재현: 커밋된 manifest의 원문 203개(약 33MB)를 국가법령정보센터에서 받고 sha256 대조(불일치 시 exit 1)
	$(PY) scripts/collect_lawgo.py fetch-manifest

corpus-v2:          ## 재현(v2): 코퍼스 v2f 250문서 원문(약 50MB)을 받고 sha256 대조(불일치 시 exit 1)
	$(PY) scripts/collect_lawgo.py fetch-manifest --corpus data/manifests/corpus_v2f.txt

evalset-v2:         ## 재현(v2): 원문을 가린 공개 평가셋 + 색인(9c6962076c81) → 평가셋 복원, 해시 대조(불일치 시 exit 1)
	PYTHONPATH=src $(PY) scripts/evalset_v2_public.py restore

evalset-v3:         ## 재현(v3): 원문을 가린 공개 평가셋 v3 + 색인(9c6962076c81) → 평가셋 복원, 해시 대조(불일치 시 exit 1)
	PYTHONPATH=src $(PY) scripts/evalset_v3_public.py restore

evalset-v1:         ## 재현(v1): 원문을 가린 공개 평가셋 v1·사람 질문 초본 + 색인(bcd0c8bef0a3) → 원래 경로에 복원, 잠금 해시 대조(불일치 시 exit 1)
	PYTHONPATH=src $(PY) scripts/evalset_v1_public.py restore

index:              ## 재현: CONFIG의 인덱스 빌드(파싱·청킹 → 임베딩·DB 적재. P620: DB·GPU, 모델은 build_index.py download-model로 먼저)
	$(PY) scripts/build_index.py all --config $(CONFIG)

eval:               ## 최종 설정 E4로 동결 평가셋 v1 dev 검색 평가(P620: DB·GPU). 다른 실험: make eval CONFIG=configs/<실험>.yaml. test는 P4 승인 뒤에만
	$(PY) -m ragkit.runner --config $(CONFIG) --split $(SPLIT)

demo:               ## 라이브 데모 서버(127.0.0.1:8770, P620: DB·GPU). 공개는 Cloudflare Tunnel 등 앞단에서
	$(PY) -m ragkit.demo --config $(CONFIG)

ci:                 ## CI(GitHub Actions)와 같은 점검: 단위 테스트 + 기준 상태 정합성 + DB·GPU 없는 스모크 평가
	$(PY) -m pytest -q
	$(PY) -m ragkit.plan check
	$(PY) -m ragkit.runner --config configs/exp_00_smoke.yaml --split dev --out results/ci

compare:            ## make compare A=results/<run>_dev B=results/<run>_dev  (확실한 하락이면 exit 1)
	$(PY) -m ragkit.compare $(A) $(B)

db-up:              ## PostgreSQL + pgvector (.env 필요)
	docker compose up -d db

db-down:
	docker compose down

ollama-pull:        ## 생성 모델 후보 3종 받기 (받은 뒤 digest를 configs/base.yaml에 기록)
	$(OLLAMA) pull qwen3.6:27b
	$(OLLAMA) pull gemma4:26b
	$(OLLAMA) pull exaone3.5:32b
	$(OLLAMA) list

ollama-check:       ## 실험 전 점검: 다른 서비스가 모델을 올려 두었는지, VRAM
	$(OLLAMA) --version
	$(OLLAMA) ps
	nvidia-smi --query-gpu=memory.used,memory.total --format=csv

gpu:                ## 서빙 중 VRAM 사용량 확인
	nvidia-smi --query-gpu=memory.used,memory.total --format=csv

proposal-check:     ## 제안 기록(plan/proposals.jsonl) 형식 점검(R-120)
	$(PY) -m ragkit.plan proposal-check
