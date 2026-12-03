from ragkit import pii


def test_masks_identifiers_without_keeping_values():
    t = "성명: 홍길동 (서명)\n주민등록번호 900101-1234567, 문의 02-733-7360, 휴대 010-1234-5678, a.b@law.go.kr\n입금계좌번호 : 123-456-78901 예금주"
    m, hits = pii.mask(t)
    for v in ("홍길동", "900101-1234567", "02-733-7360", "010-1234-5678", "a.b@law.go.kr", "123-456-78901"):
        assert v not in m
    assert sorted(h.kind for h in hits) == ["ACCOUNT", "EMAIL", "NAME", "PHONE", "PHONE", "RRN"]
    assert "[이름]" in m and "[계좌번호]" in m and "예금주" in m


def test_known_false_positives_stay():
    for t in ("| 성명 | 연령 | 성별 |", "담당자 : 예산에 반영한다", "안전담당자로 지정한다", "신청인 제출서류",
              "L3 스위치 ND-0001-0001-2019", "2026. 11. 26. 개정", "금액 1,234,567원", "제12조제3항"):
        assert pii.mask(t)[0] == t, t


def test_review_sample_takes_all_masked_then_risky_deterministic():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("pr", Path(__file__).parents[1] / "scripts/pii_review.py")
    pr = importlib.util.module_from_spec(spec); spec.loader.exec_module(pr)
    ch = [{"chunk_id": f"m{i}", "doc_id": "d", "text": "문의 [전화번호]"} for i in range(3)] + \
         [{"chunk_id": f"r{i}", "doc_id": "d", "text": f"연락처 칸 {i}"} for i in range(80)] + \
         [{"chunk_id": f"n{i}", "doc_id": "d", "text": "제1조 목적"} for i in range(20)]
    a, b = pr.sample(ch, "seed"), pr.sample(ch, "seed")
    assert a == b and len(a) == 50
    assert [x["chunk_id"] for x in a[:3]] == ["m0", "m1", "m2"] and all(x["chunk_id"].startswith("r") for x in a[3:])
