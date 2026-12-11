import json

from ragkit import verify as V


def rec(id_, covers, methods=("다른 구현 대조", "다른 환경 재현"), verdict="통과", passes=True, fixes=""):
    return {"id": id_, "date": "2026-11-27", "covers": covers, "scope": "s", "verdict": verdict,
            "verifier": "Claude", "fixes": fixes,
            "checks": [{"what": f"c{i}", "method": m, "result": "r", "pass": passes} for i, m in enumerate(methods)]}


BASE = {"id": "V0", "baseline": True, "commit": "base000"}
C = [("aaaaaaa1", "[P1] feat: 파서 어댑터"), ("bbbbbbb2", "[P1] verify: aaaaaaa 검증"),
     ("ccccccc3", "[P1] feat: 정답 Markdown"), ("ddddddd4", "[P1] gate: 무시")]


def test_unit_subjects():
    assert V.is_unit("[P1] feat: x") and V.is_unit("[P0] fix(parser): x") and V.is_unit("[P1] data: x")
    assert not V.is_unit("[P1] verify: x") and not V.is_unit("[P1] gate: x")
    assert V.is_unit("docs: x")   # 체크포인트 도입 때 사양 변경: 접두 없는 커밋도 단위 작업


def test_one_pending_latest_is_allowed_but_two_is_not():
    log = [BASE, rec("V1", ["aaaaaaa"])]
    assert V.check_log(C, log) == []                      # 최근 ccccccc만 미검증 → 허용
    assert any("검증 없이" in p for p in V.check_log(C, [BASE]))   # aaaaaaa·ccccccc 둘 다 미검증


def test_regression_tests_alone_are_not_verification():
    r = rec("V1", ["aaaaaaa"], methods=("회귀 테스트", "회귀 테스트"))
    assert any("회귀 테스트만" in p for p in V.record_problems(r))
    assert "aaaaaaa" not in V.covered([r])


def test_failed_or_malformed_record_does_not_cover():
    assert "aaaaaaa" not in V.covered([rec("V1", ["aaaaaaa"], verdict="실패", passes=False)])
    assert "aaaaaaa" not in V.covered([rec("V1", ["aaaaaaa"], verdict="통과", passes=False)])  # 판정 모순
    assert "aaaaaaa" not in V.covered([rec("V1", ["aaaaaaa"], verdict="수정 후 통과")])        # fixes 없음
    assert "aaaaaaa" not in V.covered([rec("V1", ["aaaaaaa"], methods=("다른 구현 대조",))])     # 항목 1개
    assert "aaaaaaa" not in V.covered([rec("V1", ["aaaaaaa"], methods=("눈대중", "다른 환경 재현"))])


def test_commit_guard_blocks_until_record_is_staged():
    log = [BASE, rec("V1", ["aaaaaaa"])]
    assert V.commit_guard(C, log, None)                    # ccccccc 미검증인데 기록 없이 커밋 → 막음
    staged = log + [rec("V2", ["ccccccc"])]
    assert V.commit_guard(C, log, staged) is None          # 덮는 기록을 함께 올리면 허용
    assert V.commit_guard(C[:2], log, None) is None        # 미검증 없으면 무엇이든 허용
    bad = log + [rec("V2", ["ccccccc"], methods=("회귀 테스트", "회귀 테스트"))]
    assert V.commit_guard(C, log, bad)                     # 회귀 테스트만 적은 기록은 인정 안 함


def test_committed_log_is_valid():
    log = V.load_log()
    assert V.baseline(log) and all(not V.record_problems(r) for r in log)
    json.dumps(log, ensure_ascii=False)


def test_any_commit_except_verify_gate_is_a_unit():
    # 접두 없는 커밋으로 검증을 피할 수 없어야 한다
    assert V.is_unit("docs: 접두 없음") and V.is_unit("[P1] docs: x") and V.is_unit("Merge branch x")
    assert not V.is_unit("[P1] verify: x") and not V.is_unit("[P0] gate: P1 진입 통과")


# --- I-073 원문 발췌 커밋 차단 ---
def test_source_hits_flags_verbatim_overlap_and_respects_allowlist():
    import numpy as np
    src = "보수는 가상기관 직원보수규정에 의하여 매월 이십오일에 지급하며 세부 사항은 따로 정한다."
    keys = np.unique(np.array(V._window_keys(src), dtype=np.int64))
    quoted = '{"context": "…가상기관 직원보수규정에 의하여 매월 이십오일에 지급하며 세부 사항은 따로 정한다…"}'
    assert V.source_hits([("plan/evidence/x.json", quoted)], keys) == ["plan/evidence/x.json"]
    # 공백·줄바꿈만 다른 발췌도 잡는다
    assert V.source_hits([("a.md", quoted.replace("매월", "매 월"))], keys) == ["a.md"]
    # 30자 미만 인용·이름만은 통과
    assert V.source_hits([("a.md", "직원보수규정 참조")], keys) == []
    # 허용 목록(v1 기존 파일)은 건너뜀
    assert V.source_hits([("data/evalset/evalset_v1.jsonl", quoted)], keys) == []


def test_refgraph_strip_source_removes_excerpt_fields():
    import importlib.util, pathlib
    p = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "v2_refgraph.py"
    spec = importlib.util.spec_from_file_location("v2_refgraph", p)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    obj = {"items": [{"id": "S1", "context": "원문", "name": "보수규정"}],
           "docs": [{"doc_id": "d", "unnamed_examples": ["원문"], "unnamed": 1}]}
    out = m.strip_source(obj)
    assert out == {"items": [{"id": "S1", "name": "보수규정"}], "docs": [{"doc_id": "d", "unnamed": 1}]}
    assert obj["items"][0]["context"] == "원문"   # 전체본은 그대로


# --- R-120 제안 검증 강제 ---
def _prop(**kw):
    rec = {"id": "P-001", "question": "무엇을 먼저?", "recommended": "A",
           "options": [{"label": "A"}, {"label": "B"}],
           "checks": [{"option": "A", "what": "A 전제", "method": "원본 재계산", "result": "확인", "pass": True},
                      {"option": "B", "what": "B 전제", "method": "직접 관찰", "result": "확인", "pass": True},
                      {"option": "권장 근거", "what": "A가 나은가", "method": "원본 재계산", "result": "비교", "pass": True}]}
    rec.update(kw)
    return rec


def test_proposal_problems_requires_checks_per_option_and_recommendation():
    assert V.proposal_problems(_prop()) == []
    no_b = _prop(checks=[c for c in _prop()["checks"] if c["option"] != "B"])
    assert any("'B'의 검증이 없음" in p for p in V.proposal_problems(no_b))
    no_rec = _prop(checks=[c for c in _prop()["checks"] if c["option"] != "권장 근거"])
    assert any("권장 근거" in p for p in V.proposal_problems(no_rec))
    regress = _prop(checks=[dict(c, method="회귀 테스트") for c in _prop()["checks"]])
    assert any("회귀 테스트" in p for p in V.proposal_problems(regress))
    assert any("선택지에 없음" in p for p in V.proposal_problems(_prop(recommended="C")))
    # 권장안을 안 적으면 권장 근거는 요구하지 않음
    assert V.proposal_problems(_prop(recommended=None, checks=_prop()["checks"][:2])) == []


def test_proposal_guard_text_blocks_without_valid_id():
    recs = [_prop()]
    assert "P-0xx" in V.proposal_guard_text('[{"question":"A? B?"}]', recs)
    assert "기록 없음" in V.proposal_guard_text("P-002 질문", recs)
    assert V.proposal_guard_text("검증: P-001", recs) is None
    assert "형식" in V.proposal_guard_text("P-001", [_prop(checks=[])])


def test_git_commits_without_baseline_in_history(tmp_path):
    # 이력을 정리한 공개 사본(I-073): 검증 기록의 기준 커밋이 없으면 처음부터 센다(오류 대신)
    import subprocess
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
           "PATH": __import__("os").environ["PATH"], "HOME": str(tmp_path)}
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True, env=env)
    (tmp_path / "a.txt").write_text("a")
    subprocess.run(["git", "add", "a.txt"], cwd=tmp_path, check=True, env=env)
    subprocess.run(["git", "commit", "-q", "-m", "공개본"], cwd=tmp_path, check=True, env=env)
    got = V.git_commits("569c3d37baeb3da96b7bf057ab3fe00fa75b2d89", cwd=tmp_path)
    assert [s for _, s in got] == ["공개본"]
    log = [{"id": "V000", "baseline": True, "commit": "569c3d37baeb3da96b7bf057ab3fe00fa75b2d89"}]
    assert not [p for p in V.check_log(got, log) if "미검증" in p]   # 공개본 커밋 1개는 '가장 최근 미검증 1개'로 허용


def test_two_digit_phase_verify_commit_is_not_unit():
    # I-091: [P10] verify 커밋이 단위 작업으로 잡혀 체크포인트가 막혔음
    from ragkit.verify import is_unit
    assert not is_unit("[P10] verify: 검수 화면 V237 (R-186)")
    assert not is_unit("[P12] gate: v3 종료")
    assert is_unit("[P10] 평가셋 v3 초안")
    assert not is_unit("[P9] verify: x")
