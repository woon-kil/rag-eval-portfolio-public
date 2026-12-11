import json

import pytest

from ragkit import watch as W


def _row(qid, hit, rr, qtype="fact", group=None, oo=0.0):
    return {"q_id": qid, "qtype": qtype, "hit@5": hit, "rr@10": rr, "group": group or qid, "other_org_top5": oo}


def _set(rows):
    return {r["q_id"]: r for r in rows}


BASE = _set([_row(f"q{i}", 1, 1.0, group=f"g{i % 10}") for i in range(40)] + [_row("t1", 1, 0.5, "twohop")])


def test_no_change_is_ok():
    j = W.judge(BASE, json.loads(json.dumps(BASE)))
    assert j["verdict"] == "ok" and j["lost_hit5"] == [] and j["certain_drops"] == []


def test_single_lost_item_is_caught_even_without_certain_drop():
    # P9 실제 사례(후보 100)처럼 신뢰구간 상한이 0이어도, 맞던 문항이 틀리면 잡는다
    new = json.loads(json.dumps(BASE))
    new["q3"].update({"hit@5": 0, "rr@10": 0.0})
    j = W.judge(BASE, new)
    assert j["verdict"] == "regression" and j["lost_hit5"] == ["q3"]


def test_broad_drop_is_certain():
    new = json.loads(json.dumps(BASE))
    for i in range(0, 40, 2):
        new[f"q{i}"]["rr@10"] = 0.5
    j = W.judge(BASE, new)
    assert any("rr@10" in d for d in j["certain_drops"]) and j["verdict"] == "regression"


def test_new_other_org_chunk_is_caught():
    new = json.loads(json.dumps(BASE))
    new["t1"]["other_org_top5"] = 0.2
    assert W.judge(BASE, new)["other_org_new"] == ["t1"]


def test_changed_item_set_is_error():
    new = dict(BASE)
    new.pop("q1")
    assert W.judge(BASE, new)["verdict"] == "error"


def test_other_gpu_users_ignores_own_processes():
    cmds = {11: "/x/.venv/bin/python -m ragkit.demo --port 8770", 22: "/usr/bin/ffmpeg -hwaccel cuda", 33: "python -m ragkit.watch run"}
    out = W.other_gpu_users("11, 308 MiB\n22, 900 MiB\n33, 3000 MiB\n", lambda p: cmds.get(p, ""))
    assert len(out) == 1 and out[0].startswith("pid 22")


def test_recent_llm_requests_counts_generation_calls():
    log = '[GIN] | 200 | POST "/api/chat"\n[GIN] | 200 | GET "/api/ps"\n[GIN] | 200 | POST "/api/generate"\n'
    assert W.recent_llm_requests(log) == 2


@pytest.fixture
def wdir(tmp_path, monkeypatch):
    monkeypatch.setattr(W, "WATCH_DIR", tmp_path / "watch")
    monkeypatch.setattr(W, "git_head", lambda: "abc123")
    return tmp_path


def _write_run(d, rows):
    d.mkdir(parents=True)
    (d / "retrieval.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows.values()), encoding="utf-8")
    return d


def test_run_once_without_baseline_is_error(wdir):
    assert W.run_once(pre=lambda: {"busy": False})["status"] == "error"


def test_run_once_defers_when_gpu_busy(wdir):
    # 결함 주입: 다른 프로젝트가 GPU를 쓰는 상황이면 평가하지 않고 미룬다
    base = _write_run(wdir / "base", BASE)
    W.save_state({"baseline_dir": str(base)})
    called = []
    rep = W.run_once(pre=lambda: {"busy": True, "gpu_others": ["pid 22"]}, evaluate=lambda c: called.append(c))
    assert rep["status"] == "deferred" and called == []
    assert "last_checked_commit" not in W.load_state()            # 미룬 실행은 '확인함'으로 치지 않는다


def test_run_once_judges_and_skips_same_commit(wdir):
    base = _write_run(wdir / "base", BASE)
    W.save_state({"baseline_dir": str(base)})
    bad = json.loads(json.dumps(BASE))
    bad["q5"].update({"hit@5": 0, "rr@10": 0.0})
    newd = _write_run(wdir / "new", bad)
    rep = W.run_once(pre=lambda: {"busy": False}, evaluate=lambda c: newd)
    assert rep["status"] == "regression" and rep["judge"]["lost_hit5"] == ["q5"]
    again = W.run_once(pre=lambda: {"busy": False}, evaluate=lambda c: newd)
    assert again["status"] == "unchanged"
    assert W.run_once(force=True, pre=lambda: {"busy": False}, evaluate=lambda c: newd)["status"] == "regression"


def test_summary_line_lists_lost_items():
    line = W.summary_line({"status": "regression", "commit": "abc", "judge": {"lost_hit5": ["h004", "s149"]}})
    assert "맞던 문항이 틀림 2개" in line and "h004" in line


def test_notify_without_url_does_not_fail(monkeypatch):
    monkeypatch.delenv("WATCH_WEBHOOK_URL", raising=False)
    assert W.notify("x").startswith("알림 주소 없음")


def test_summary_separates_caution_from_certain_drop():
    caution = W.summary_line({"status": "regression", "commit": "a", "judge": {"lost_hit5": ["h004"], "gained_hit5": ["s1"], "certain_drops": []}})
    assert "주의(문항 단위)" in caution and "새로 맞은 문항 1개" in caution
    drop = W.summary_line({"status": "regression", "commit": "a", "judge": {"lost_hit5": ["h004"], "certain_drops": ["전체 rr@10 평균 -0.05"]}})
    assert "확실한 하락" in drop


def test_summary_mentions_stale_demo_and_unreachable_demo_is_none():
    assert "rag-demo" in W.summary_line({"status": "ok", "commit": "a", "demo_restart_needed": True})
    assert W.demo_restart_needed("http://127.0.0.1:9/none") is None


def test_notify_sends_named_user_agent(monkeypatch):
    seen = {}

    class R:
        status = 200
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake(req, timeout):
        seen["ua"] = req.get_header("User-agent")
        seen["body"] = req.data.decode()
        return R()
    monkeypatch.setattr(W.urllib.request, "urlopen", fake)
    assert W.notify("안녕", "https://example.test/hooks/x") == "보냄(200)"
    assert seen["ua"] == "rag-eval-watch/1.0" and "안녕" in seen["body"]


def test_run_once_uses_baseline_config(wdir):
    base = _write_run(wdir / "base", BASE)
    W.save_state({"baseline_dir": str(base), "config": "configs/exp_v3_e5_org.yaml"})
    seen = []
    rep = W.run_once(pre=lambda: {"busy": False}, evaluate=lambda c: (seen.append(c), base)[1])
    assert seen == ["configs/exp_v3_e5_org.yaml"] and rep["config"] == "configs/exp_v3_e5_org.yaml"
    assert rep["status"] == "ok"


def test_latency_needs_two_consecutive_overruns():
    assert W.latency_check(450, [600])["breach"] is False
    one = W.latency_check(700, [300])
    assert one["over"] and not one["breach"]
    assert W.latency_check(700, [650])["breach"] is True
    assert W.latency_check(None, [900])["breach"] is False


def test_latency_breach_turns_ok_into_regression(wdir):
    base = _write_run(wdir / "base", BASE)
    new = _write_run(wdir / "new", BASE)
    (new / "latency.json").write_text('{"p95_ms": 800}', encoding="utf-8")
    W.save_state({"baseline_dir": str(base), "latency_history": [720]})
    rep = W.run_once(pre=lambda: {"busy": False}, evaluate=lambda c: new)
    assert rep["status"] == "regression" and rep["latency"]["breach"]
    assert "지연 초과" in W.summary_line(rep)


def test_regression_lists_cause_commits_and_suggests_revert(wdir, monkeypatch):
    base = _write_run(wdir / "base", BASE)
    bad = json.loads(json.dumps(BASE)); bad["q2"].update({"hit@5": 0, "rr@10": 0.0})
    newd = _write_run(wdir / "new", bad)
    W.save_state({"baseline_dir": str(base), "last_ok_commit": "aaa111"})
    monkeypatch.setattr(W, "cause_candidates", lambda since, head: ["bbb222 설정 후보 100", "ccc333 문서"] if since == "aaa111" else [])
    rep = W.run_once(pre=lambda: {"busy": False}, evaluate=lambda c: newd)
    assert rep["causes"][0].startswith("bbb222") and "git revert bbb222" in rep["suggestion"]


def test_ok_suggests_baseline_update_and_records_last_ok(wdir):
    base = _write_run(wdir / "base", BASE)
    W.save_state({"baseline_dir": str(base), "baseline_commit": "old000"})
    rep = W.run_once(pre=lambda: {"busy": False}, evaluate=lambda c: base)
    assert rep["status"] == "ok" and rep["suggestion"] == ""            # 순위가 모두 같으면 갱신 제안 없음
    assert W.load_state()["last_ok_commit"] == "abc123"
    better = json.loads(json.dumps(BASE)); better["t1"]["rr@10"] = 1.0
    newd = _write_run(wdir / "better", better)
    rep2 = W.run_once(force=True, pre=lambda: {"busy": False}, evaluate=lambda c: newd)
    assert rep2["status"] == "ok" and "순위가 바뀐 문항 1개" in rep2["suggestion"] and "set-baseline" in rep2["suggestion"]


def test_doc_change_notice_once_and_only_when_changed(tmp_path):
    log = tmp_path / "log"; log.mkdir()
    st = {}
    assert W.doc_change_notice(st, log) is None                       # 기록 없음
    (log / "2026-11-30.json").write_text('{"date":"2026-11-30","checked":246,"errors":[],"changed":[]}', encoding="utf-8")
    assert W.doc_change_notice(st, log) is None and st["last_change_log"] == "2026-11-30.json"   # 개정 0: 조용히 봤음
    (log / "2026-12-07.json").write_text(json.dumps({"date": "2026-12-07", "checked": 246, "errors": [],
        "changed": [{"seq": "1", "title": "가짜 보수규정"}, {"seq": "2", "title": "가짜 여비규정"}]}, ensure_ascii=False), encoding="utf-8")
    dc = W.doc_change_notice(st, log)
    assert dc["n"] == 2 and dc["titles"] == ["가짜 보수규정", "가짜 여비규정"]
    assert W.doc_change_notice(st, log) is None                       # 같은 결과는 한 번만 알림
    line = W.summary_line({"status": "unchanged", "commit": "a", "doc_changes": dc})
    assert "문서 개정 2건" in line and "가짜 보수규정" in line and "별도 버전 작업" in line


def test_main_notifies_doc_change_even_without_commit(wdir, monkeypatch, tmp_path):
    log = tmp_path / "log"; log.mkdir()
    (log / "2026-12-07.json").write_text('{"date":"2026-12-07","errors":[{"seq":"9","error":"x"}],"changed":[]}', encoding="utf-8")
    monkeypatch.setattr(W, "CHANGE_LOG_DIR", log)
    monkeypatch.setattr(W, "demo_restart_needed", lambda: None)
    sent = []
    monkeypatch.setattr(W, "notify", lambda text, url=None: sent.append(text) or "보냄(200)")
    base = _write_run(wdir / "base", BASE)
    W.save_state({"baseline_dir": str(base), "last_checked_commit": "abc123"})   # 새 커밋 없음
    assert W.main(["run"]) == W.EXIT["unchanged"]
    assert len(sent) == 1 and "개정 감지 오류 1건" in sent[0]
    assert W.main(["run"]) == W.EXIT["unchanged"] and len(sent) == 1           # 두 번째엔 안 보냄


def test_change_label_uses_new_version_not_old_title():   # I-096
    c = {"seq": "1", "title": "1. (공간정보품질관리원) 계약사무처리규정 [시행 2025. 2. 20.] [공간정보품질관리원규정 , 202",
         "new_versions": [{"seq": "2", "eff": "2026. 6. 25.", "kind": "일부개정"}]}
    assert W.change_label(c) == "(공간정보품질관리원) 계약사무처리규정 → 새 판 시행 2026. 6. 25. 일부개정"
    assert "2025" not in W.change_label(c)
    assert W.change_label({"seq": "9", "title": "2. 보수규정 [시행 2024. 1. 1.]"}) == "보수규정"


def test_judge_cli_exit_codes(tmp_path, monkeypatch):     # 재현용 judge(P12)
    monkeypatch.setattr(W, "_rows", lambda d: {"x": d.name})
    monkeypatch.setattr(W, "judge", lambda b, n: {"verdict": "regression" if n["x"] == "bad" else "ok", "n": 1})
    assert W.main(["judge", str(tmp_path / "base"), str(tmp_path / "bad")]) == 1
    assert W.main(["judge", str(tmp_path / "base"), str(tmp_path / "same")]) == 0
