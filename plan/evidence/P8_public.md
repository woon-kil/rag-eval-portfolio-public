# P8 공개 준비: 원문 없는 새 저장소와 README 재현 (R-165, I-073)

- 날짜: 2026-12-03
- 사람 결정: "공개 준비 먼저 (권장)". 새 저장소는 비공개로 만들고, 실제 공개 전환은 따로 묻는다.

## 1. 지금 저장소 HEAD에서 원문 없애기 (f7ec4ac, V210)

| 파일 | 원문 일치 줄(30자) | 처리 |
|---|---|---|
| data/evalset/evalset_v1.jsonl | 184 | 문서 ID·위치로 가린 공개본 `evalset_v1.public.jsonl`(306행 중 241행 가림)로 바꿈. 원본은 추적에서 빼고 gitignore |
| data/evalset/human_v0.jsonl | 38 | 같은 방식 `human_v0.public.jsonl`(50행 중 42행) |
| tests/test_metrics.py | 2 | 테스트 문장을 지어낸 문장으로 바꿈(숫자·구조는 같게) |
| plan/evidence/P3_failure_check.json, P3_failures.json | 각 1 | 원문 인용 부분을 `[원문 n자 생략: 문서ID@위치]`로 바꿈 |

- 복원: `make evalset-v1`이 v1 색인(bcd0c8bef0a3) 청크로 원래 경로에 되살리고, 원래 잠금 sha256(evalset_v1 1c6b10750bd8, human_v0 54caad071969)과 대조한다.
- 검사 키: 맥북의 색인 사본 11개. v1 색인 bcd0c8bef0a3과 v2 색인 9c6962076c81이 들어 있고, 키는 5,211,414개다. 파싱에 실패한 v1 문서 1개(I-048)는 색인에 없어 검사하지 못했다(미확인).

## 2. 새 비공개 저장소 (e098397 스크립트, V212)

- `scripts/export_public.sh`로 새 저장소를 만들었다.
  - HEAD 파일만 꺼낸다(git archive).
  - README의 clone 주소를 새 저장소로 바꾼다.
  - 모든 파일을 원문 검사한다. 한 건이라도 일치하면 멈춘다.
  - 새 이력 1커밋을 만든다.
- 저장소는 github.com/woon-kil/rag-eval-portfolio-public이다.
  - 비공개(PRIVATE)로 만들었다.
  - 커밋은 1개다(86d5fb1, 원본 저장소 1c02a91 기준).
- 전체 이력 검사: GitHub에서 새로 clone해 모든 커밋의 모든 파일(blob 290개)을 훅과 같은 30자 검사로 대조했다. 허용 목록은 쓰지 않았다.
  - 원문 일치: 0
  - 텍스트가 아닌 파일: 0
- GitHub Actions CI(run 47067654892)는 success였다.

## 3. 새 저장소로 README 재현 (P620)

### v1 (README 1~7단계)

- 실행 전 확인(17:35): GPU 1MiB이고 실행 중인 모델은 없었다. 최근 30분 동안 Ollama 요청은 0건이었고, 5433 포트는 비어 있었다.
- 새 저장소 묶음으로 `/tmp`에 clone했다. DB는 분리했다(5433, 새 볼륨).

| 단계 | 시간 | 결과 |
|---|---|---|
| install-locked | 2초 | uv 캐시 |
| `make corpus` | 6분 8초 | 203개 새로 받음, 불일치 0 |
| 모델 | 0초 | 캐시 |
| `make index` | 14분 12초 | bcd0c8bef0a3, 문서 200(파싱 실패 1, I-048), 청크 9,596, chunks_sha256 a43fa97a(맥북 사본과 같음), 임베딩 9,417건 새로 계산 |
| `make evalset-v1` | 0초 | evalset_v1 1c6b10750bd8·human_v0 54caad071969 잠금과 일치 |
| `make eval` | 1분 34초 | E4 dev 174문항 Recall@5 0.9598·MRR@10 0.8762(README 기대값 0.960·0.876) |

- 원래 실행(results/a4cbf0f4fa88_dev)과 문항별로 대조했다. 174문항 모두 원래 필드가 같았다.
- 다른 것은 v2에서 추가한 기록 필드 3개(top5_doc_ids, other_org_top5, group)뿐이다. 원래 실행에는 이 필드가 없다.

### v2

v2는 같은 날 P620에서 새 clone으로 확인했다(P8_repro_v2.md). 그때 쓴 공개본 파일과 복원 코드는 새 저장소에 그대로 들어 있다.

## 정리

P620의 임시 폴더 6.0GB, 묶음 파일, DB 컨테이너·볼륨·네트워크는 사람 승인 뒤 지웠고, 남은 것이 없음을 확인했다.

## 공개 전환 전에 사람이 볼 것(미결)

- AGENTS.md와 `.cursor/rules`에 맥북·P620 사용자 경로가 3곳 있다(`/Users/…`, `/home/…`). 비밀값, 내부 IP, 토큰은 찾지 못했다.
- 개인정보 검사(ragkit.pii)에 걸린 것은 검사기 코드와 그 테스트의 예시값뿐이다.
- 새 저장소를 공개로 바꾸는 것은 사람이 결정한다.
