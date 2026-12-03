"""평가셋 v2 공개본 만들기·복원(I-073, P8 재현).

    PYTHONPATH=src .venv/bin/python scripts/evalset_v2_public.py make      # 맥북: 잠긴 평가셋 → 원문을 가린 공개본(커밋)
    PYTHONPATH=src .venv/bin/python scripts/evalset_v2_public.py restore   # 재현: 공개본 + 색인 → 평가셋 복원, 해시 확인

공개 보기(public view) = 잠긴 평가셋(data/evalset/evalset_v2.lock.json의 파일)에서 meta.old_value(옛 판 원문 조각,
코퍼스에 없어 위치로 가릴 수 없음)만 뺀 것. 평가(검색·채점)는 old_value를 쓰지 않는다.
공개용 잠금 data/evalset/evalset_v2.public.lock.json에 공개 보기 sha256과 원래 잠금 sha256을 함께 둔다.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragkit.gold_validity import index_lines  # noqa: E402
from ragkit.redact import redact, restore, whole_texts  # noqa: E402

INDEX = ROOT / "data/index/9c6962076c81"
LOCK = ROOT / "data/evalset/evalset_v2.lock.json"
PUB = ROOT / "data/evalset/evalset_v2.public.jsonl"
PUB_LOCK = ROOT / "data/evalset/evalset_v2.public.lock.json"
RESTORED = ROOT / "data/evalset/evalset_v2.restored.jsonl"     # gitignore(원문 포함)
TEXT_FIELDS = ("question", "answer", "evidence")


def public_view(row: dict) -> dict:
    row = json.loads(json.dumps(row, ensure_ascii=False))
    if "meta" in row:
        row["meta"].pop("old_value", None)
    return row


def dump(rows: list[dict]) -> str:
    return "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"


def make() -> None:
    from ragkit.verify import _window_keys, source_keys
    import numpy as np
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    src = ROOT / lock["path"]
    if hashlib.sha256(src.read_bytes()).hexdigest() != lock["sha256"]:
        raise SystemExit("잠긴 평가셋이 잠금 해시와 다름")
    W = whole_texts(index_lines(INDEX))
    keys = source_keys(ROOT)

    def leaks(v) -> bool:
        parts = [v] if isinstance(v, str) else [p for p in v["pieces"] if isinstance(p, str)]
        ks = np.array([k for t in parts for k in _window_keys(t)], dtype=np.int64)
        if not ks.size:
            return False
        i = np.searchsorted(keys, ks).clip(max=len(keys) - 1)
        return bool((keys[i] == ks).any())

    def hide(text, docs):
        v = redact(text, docs, W)
        if text and leaks(v):                              # 다른 문서 원문과 겹치면 전체 문서에서 다시 찾음
            v = redact(text, list(W), W)
            if leaks(v):
                raise SystemExit(f"원문을 다 가리지 못함: {text[:10]}…")
        return v

    views = [public_view(json.loads(ln)) for ln in src.read_text(encoding="utf-8").splitlines() if ln.strip()]
    out = []
    for r in views:
        m = r.get("meta", {})
        docs = [r.get("doc_id"), m.get("src_doc")]
        p = dict(r)
        for f in TEXT_FIELDS:
            if p.get(f):
                p[f] = hide(p[f], docs)
        if m:
            pm = dict(m)
            if pm.get("src_line"):
                pm["src_line"] = hide(pm["src_line"], [m.get("src_doc"), r.get("doc_id")])
            if pm.get("aux_evidence"):
                pm["aux_evidence"] = [hide(a, docs) for a in pm["aux_evidence"]]
            p["meta"] = pm
        out.append(p)
    PUB.write_text(dump(out), encoding="utf-8")
    sha_view = hashlib.sha256(dump(views).encode("utf-8")).hexdigest()
    PUB_LOCK.write_text(json.dumps({
        "version": "evalset-v2-public", "public": str(PUB.relative_to(ROOT)), "restored": str(RESTORED.relative_to(ROOT)),
        "sha256_public_view": sha_view, "source_lock_sha256": lock["sha256"], "index_hash": "9c6962076c81",
        "n": len(out), "dropped_fields": ["meta.old_value"],
        "how": "scripts/evalset_v2_public.py restore — 색인 청크로 원문 위치를 채워 공개 보기를 만들고 sha256_public_view와 대조"},
        ensure_ascii=False, indent=1), encoding="utf-8")
    back = do_restore(W)
    print(json.dumps({"n": len(out), "sha256_public_view": sha_view[:12], "restore_ok": back == sha_view}, ensure_ascii=False))


def do_restore(W: dict[str, str] | None = None) -> str:
    W = W or whole_texts(index_lines(INDEX))
    rows = []
    for ln in PUB.read_text(encoding="utf-8").splitlines():
        r = json.loads(ln)
        for f in TEXT_FIELDS:
            if f in r:
                r[f] = restore(r[f], W)
        m = r.get("meta")
        if m:
            if "src_line" in m:
                m["src_line"] = restore(m["src_line"], W)
            if "aux_evidence" in m:
                m["aux_evidence"] = [restore(a, W) for a in m["aux_evidence"]]
        rows.append(r)
    text = dump(rows)
    RESTORED.write_text(text, encoding="utf-8")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main(cmd: str) -> int:
    if cmd == "make":
        make()
        return 0
    want = json.loads(PUB_LOCK.read_text(encoding="utf-8"))["sha256_public_view"]
    got = do_restore()
    ok = got == want
    print(json.dumps({"restored": str(RESTORED.relative_to(ROOT)), "sha256": got[:12], "match": ok}, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "restore"))
