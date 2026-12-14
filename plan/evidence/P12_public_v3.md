# P12 공개 저장소 v3.0 (R-206)

- 사람 승인: "진행"(2026-12-11 22:05). 질문은 "공개 저장소에 v3 내용을 검사한 뒤 올리고 v3.0 릴리스를 만들까요?"였다.
- 내보내기: `scripts/export_public.sh /tmp/pubv3-export woon-kil/rag-eval-portfolio-public`
  - 원본 저장소 471a359의 추적 파일만 꺼냈다.
  - 원문 30자 검사(허용 목록 없이): 파일 342개 중 원문 일치 0개.
- 비밀값 점검(grep): 웹훅 주소·API 키는 0건이었다. `POSTGRES_PASSWORD=`가 걸린 것은 tests/test_store_dsn.py의 시험용 값 `pw`뿐이다.
- 공개 저장소에는 새 커밋을 얹었다. 기존 이력(2c80ef5)을 그대로 두고 8769087을 일반 push했다(강제 push 아님).
  - 올린 트리는 검사한 내보내기 폴더와 diff 0이다.
- 릴리스: v3.0 "회귀 감시 루프"(Latest). v2.0은 그대로 있다.
- 확인:
  - 공개 저장소를 /tmp/pubv3-check에 새로 clone해 같은 원문 검사를 다시 돌렸다. 파일 342개 중 원문 일치 0.
  - CI는 main과 v3.0 태그 모두 success였다.
  - 원본 저장소는 PRIVATE 그대로다.
