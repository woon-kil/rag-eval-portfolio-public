# 게이트 증거 파일

에이전트가 현재 Phase의 성공 기준을 측정해 `plan/evidence/<Phase>.json`에 남긴다.
`make gate-review`가 이 파일로 판정 자료를 만들고, 세션 시작 상태에 충족 개수를 보여준다.

```json
{
  "phase": "P0",
  "collected_at": "2026-11-28",
  "items": [
    {"criterion": "50건 이상, 기관 3곳 이상", "measured": "52건, 기관 4곳", "met": true, "source": "data/raw/manifest.csv"}
  ]
}
```

- `criterion`은 `plan/state.json`의 `success` 문구를 그대로 쓴다. 다르면 "증거 없음"으로 본다.
- `met`은 측정값으로 판단한다. 판단할 수 없으면 `false`로 두고 `measured`에 이유를 쓴다.
- 기준을 본 뒤 기준 쪽을 고치지 않는다.

# 검증 기록 (plan/verifications.jsonl)

단위 작업(제목이 `[P1] feat: …`처럼 Phase가 붙은 커밋 하나)을 마치면, 다음 단위 작업 전에
**독립된 방법**으로 검증하고 한 줄을 남긴다. 형식이 틀리거나 판정이 실패면 검증으로 인정되지 않는다.

```json
{"id": "V3", "date": "2026-11-27", "covers": ["<단위 작업 커밋 sha>"],
 "scope": "무엇을 검증했는지",
 "checks": [
   {"what": "HWP 표 개수", "method": "다른 구현 대조", "result": "pyhwp와 30/30 일치", "pass": true},
   {"what": "체크아웃 재현", "method": "다른 환경 재현", "result": "P620에서 테스트 72건 통과", "pass": true}
 ],
 "verdict": "통과", "fixes": "", "issues": [], "verifier": "Claude(작업과 다른 절차)"}
```

- `method`는 다음 중 하나: 다른 구현 대조, 원본 재계산, 직접 관찰, 다른 환경 재현, 결함 주입, 출처 재확인, 별도 에이전트, 사람 확인, 회귀 테스트.
- 검증 항목은 2개 이상이고, 회귀 테스트가 아닌 항목이 하나 이상 있어야 한다.
- 검증에서 결함을 찾아 고쳤으면 판정은 `수정 후 통과`, `fixes`에 무엇을 고쳤는지, `issues`에 이슈 대장 ID를 적고, 고친 뒤 다시 확인한 결과를 checks에 남긴다.
  고친 코드와 검증 기록은 `[P1] verify: …` 커밋 하나에 함께 담는다.
- 중요한 단위 작업(평가셋, 판정 기준, 게이트 근거가 되는 측정)은 `별도 에이전트` 또는 `사람 확인`을 포함한다.
