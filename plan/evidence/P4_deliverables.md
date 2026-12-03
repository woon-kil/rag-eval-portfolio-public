# P4 산출물 목록 (R-104)

- 날짜: 2026-11-28 · Phase P4(최종 측정·공개)의 산출물 5개와 위치

| 산출물 | 위치 | 근거 |
|---|---|---|
| test 셋 결과표 | plan/evidence/P4_test.md | test 116문항 1회(R-098): Recall@5 0.951 [0.912, 0.990], 생성 0.935 [0.892, 0.974] · V88 |
| README | README.md | 결과·구성·평가 방법·재현 절차·데모·한계. README대로 새 환경 재현 성공(P4_repro.md, V91~V93), 잠금 설치(V96) |
| 라이브 데모 | https://rag-demo.koraiagent.com | 출처(기관·규정명·조문 위치, PDF 페이지) 표시 · P4_demo.md · V94·V95 |
| 블로그 ① | [측정하고 개선하는 RAG](https://claude.ai/artifact/RDg8vvKjBGHpAd2sKV8THN) (Claude Docs) | 개선 단계 E0→E4, 머리글 효과 분해(+0.259), 하이브리드·리랭커, 남은 약점 |
| 블로그 ② | [RAG 평가를 믿을 수 있게 만드는 법](https://claude.ai/artifact/BRnZXU3A1bQfHnUWpcX4hm) (Claude Docs) | 평가셋 고정, 근거 문장 판정, 블라인드 LLM 채점과 κ, test 1회, 재현 |
| 3분 영상 | rag-eval-portfolio-3min.mp4 (채팅으로 전달, 2:55.5, 1920×1080 30fps, 무음·자막, 5,161,391B, sha256 9baeb6474708ab08…) | 7장면: 제목·문제·데모·개선 단계·평가 설계·test와 재현·마무리 |

## 블로그·영상 수치 출처

- 개선 단계·대조 실험: P3_e1_e2.md, P3_e3.md, P3_e4.md · KURE 비교: P3_kure.md · 지연: P3_latency.md
- 평가셋·판정·채점: P2_synth_review.md, P2_kappa_hit.md, P2_kappa_judge.md, P3_gen_eval.md · 실패 분류: P3_failures.md
- test·재현·데모: P4_test.md, P4_repro.md, P4_demo.md
- 영상의 데모 장면은 2026-11-28 라이브 데모 응답 3건(희망퇴직수당·북한이탈주민 가산금·사내 동호회)을 그대로 재생해 찍었다. 작업 환경에서 데모 주소에 직접 접속할 수 없어서다. 출처 발췌는 화면에 보이는 부분까지만 넣었다.

## 사람 결정 대기

- 저장소 공개 여부(현재 비공개): 공개하면 블로그·README에 저장소 링크 추가
- 블로그 ① 제목 '청킹 하나가 …' → '머리글 한 줄이 …' 변경 여부
- 영상 내레이션(선택): 녹음을 주면 음성 입힌 판 제작
