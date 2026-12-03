import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location("cl", Path(__file__).parents[1] / "scripts/collect_lawgo.py")
cl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cl)


def test_select_expand_skips_existing_caps_org_and_mixes_ext(tmp_path):
    man = tmp_path / "m.csv"
    man.write_text("doc_id,org,title,file_name,ext,bytes,sha256,source_url,page_url,license_basis,retrieved_at,dup_of,exclude\n"
                   "lawgo-1-11,A기관,보수,x,hwp,1,s,u,p,l,t,,\nlawgo-2-22,A기관,여비,x,hwp,1,s,u,p,l,t,,\n"
                   "lawgo-9-99,B기관,스텁,x,hwp,1,s,u,p,l,t,,제외\n", encoding="utf-8")
    rows = [{"seq": "1", "org": "A기관", "title": "보수", "attachments": [{"flSeq": "11", "ext": "hwp"}]},       # 이미 있음
            {"seq": "3", "org": "A기관", "title": "인사", "attachments": [{"flSeq": "33", "ext": "hwp"}]},
            {"seq": "4", "org": "A기관", "title": "회계", "attachments": [{"flSeq": "44", "ext": "pdf"}]},
            {"seq": "5", "org": "A기관", "title": "계약", "attachments": [{"flSeq": "55", "ext": "hwp"}]},       # A 5번째 → 막힘
            {"seq": "6", "org": "C기관", "title": "직제", "attachments": [{"flSeq": "66", "ext": "hwpx"}]},
            {"seq": "7", "org": "C기관", "title": "빈", "attachments": []}]
    cand = tmp_path / "c.jsonl"
    cand.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    p = cl.select_expand(cand, man, target_total=10, max_per_org=4)
    seqs = [x["seq"] for x in p]
    assert "1" not in seqs and "7" not in seqs and len(seqs) == len(set(seqs))
    assert sum(x["org"] == "A기관" for x in p) == 2                      # 기존 2 + 새 2 = 4
    assert p[0]["ext"] == "hwpx"                                          # 희소 형식 먼저
    assert len(cl.select_expand(cand, man, target_total=3, max_per_org=4)) == 1   # 평가 대상 2(스텁 제외) → 1건만


def test_org_title_handles_nested_parens_and_bare_prefix():
    assert cl.org_title("(코레일로지스(주)) 임원보수 및 복무 등에 관한 규정") == ("코레일로지스(주)", "임원보수 및 복무 등에 관한 규정")
    assert cl.org_title("((재)연구개발특구진흥재단) 안전보건관리규정") == ("(재)연구개발특구진흥재단", "안전보건관리규정")
    assert cl.org_title("대한적십자사 계약사무 시행규칙") == ("대한적십자사", "계약사무 시행규칙")
    assert cl.org_title("주식회사 에스알 취업규칙") == ("주식회사 에스알", "취업규칙")
    assert cl.org_title("취업규칙 시행세칙") == ("", "취업규칙 시행세칙")      # 첫 낱말이 규정명이면 기관 없음


def test_fetch_manifest_checks_sha_and_skips_existing(tmp_path):
    import hashlib
    good, bad = b"A-doc", b"B-doc"
    h = lambda b: hashlib.sha256(b).hexdigest()
    man = tmp_path / "m.csv"
    man.write_text("doc_id,org,title,file_name,ext,bytes,sha256,source_url,page_url,license_basis,retrieved_at,dup_of,exclude\n"
                   f"d1,A,t,x,hwp,1,{h(good)},u1,p,l,t,,\n"
                   f"d2,A,t,x,pdf,1,{h(b'expected')},u2,p,l,t,,\n"
                   f"d3,A,t,x,hwpx,1,{h(good)},u3,p,l,t,,\n", encoding="utf-8")
    files = tmp_path / "files"
    files.mkdir()
    (files / "d3.hwpx").write_bytes(good)          # 이미 있고 해시 일치 → 받지 않음
    calls = []
    served = {"u1": good, "u2": bad, "u3": b"never"}
    res = cl.fetch_manifest(man, files, fetch=lambda u: calls.append(u) or served[u])
    assert res == {"total": 3, "have": 1, "fetched": 1, "mismatch": ["d2"]}
    assert calls == ["u1", "u2"]
    assert (files / "d1.hwp").read_bytes() == good
    assert not (files / "d2.pdf").exists()          # 불일치 파일은 남기지 않음
