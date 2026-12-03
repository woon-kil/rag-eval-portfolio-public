"""평가셋 v1(사람 질문 초본 human_v0 포함) 공개본 만들기·복원(I-073, R-165).

    PYTHONPATH=src .venv/bin/python scripts/evalset_v1_public.py make      # 맥북: 잠긴 평가셋 → 원문을 가린 공개본(커밋)
    PYTHONPATH=src .venv/bin/python scripts/evalset_v1_public.py restore   # 재현: 공개본 + 색인 → 원래 경로에 복원, 잠금 해시 확인

v2와 같은 방식(scripts/evalset_v2_public.py, src/ragkit/redact.py)이다. 원문과 20자 이상 겹치는 부분을
문서 ID·위치로 바꾸고, 재현 때 v1 색인(bcd0c8bef0a3, README 재현 5단계 `make index`)의 청크로 되살린다.
v1은 빼는 필드가 없어 복원본이 원래 파일과 바이트 단위로 같아야 하며, 원래 잠금 파일의 sha256으로 확인한다.
복원 위치는 원래 경로(data/evalset/evalset_v1.jsonl, human_v0.jsonl)라 실험 설정은 그대로 쓴다.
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

INDEX_HASH = "bcd0c8bef0a3"
INDEX = ROOT / "data/index" / INDEX_HASH
EV = ROOT / "data/evalset"
SETS = {   # 이름: (원래 파일, 잠금 파일)
    "evalset_v1": (EV / "evalset_v1.jsonl", EV / "evalset_v1.lock.json"),
    "human_v0": (EV / "human_v0.jsonl", EV / "human_v0.lock.json"),
}
PUB_LOCK = EV / "evalset_v1.public.lock.json"
TEXT_FIELDS = ("question", "answer", "evidence")


def pub_path(name: str) -> Path:
    return EV / f"{name}.public.jsonl"


def dump(rows: list[dict]) -> str:
    return "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"


def make() -> None:
    import numpy as np
    from ragkit.verify import _window_keys, source_keys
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
        if text and leaks(v):
            v = redact(text, list(W), W)
            if leaks(v):
                raise SystemExit(f"원문을 다 가리지 못함: {text[:10]}…")
        return v

    lock_out = {"version": "evalset-v1-public", "index_hash": INDEX_HASH, "sets": {},
                "how": "scripts/evalset_v1_public.py restore — 색인 청크로 원문 위치를 채워 원래 경로에 쓰고 원래 잠금 sha256과 대조"}
    for name, (src, lock_f) in SETS.items():
        want = json.loads(lock_f.read_text(encoding="utf-8"))["sha256"]
        raw = src.read_bytes()
        if hashlib.sha256(raw).hexdigest() != want:
            raise SystemExit(f"{src.name}이 잠금 해시와 다름")
        rows = [json.loads(ln) for ln in raw.decode("utf-8").splitlines() if ln.strip()]
        if dump(rows).encode("utf-8") != raw:
            raise SystemExit(f"{src.name}: 다시 쓴 내용이 원래 바이트와 다름(직렬화 형식 확인 필요)")
        out = []
        for r in rows:
            p = dict(r)
            for f in TEXT_FIELDS:
                if p.get(f):
                    p[f] = hide(p[f], [r.get("doc_id")])
            out.append(p)
        pub_path(name).write_text(dump(out), encoding="utf-8")
        lock_out["sets"][name] = {"public": str(pub_path(name).relative_to(ROOT)),
                                  "restored": str(src.relative_to(ROOT)), "sha256": want, "n": len(out),
                                  "redacted_rows": sum(1 for a, b in zip(rows, out) if a != b)}
    PUB_LOCK.write_text(json.dumps(lock_out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: {"n": v["n"], "redacted_rows": v["redacted_rows"]} for k, v in lock_out["sets"].items()},
                     ensure_ascii=False))


def do_restore(name: str, W: dict[str, str], write: bool = True) -> str:
    rows = []
    for ln in pub_path(name).read_text(encoding="utf-8").splitlines():
        r = json.loads(ln)
        for f in TEXT_FIELDS:
            if f in r:
                r[f] = restore(r[f], W)
        rows.append(r)
    text = dump(rows)
    if write:
        SETS[name][0].write_text(text, encoding="utf-8")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main(cmd: str) -> int:
    if cmd == "make":
        make()
        cmd = "check"
    lock = json.loads(PUB_LOCK.read_text(encoding="utf-8"))
    W = whole_texts(index_lines(INDEX))
    ok_all = True
    for name, meta in lock["sets"].items():
        got = do_restore(name, W, write=(cmd == "restore"))
        ok = got == meta["sha256"]
        ok_all &= ok
        print(json.dumps({"set": name, "restored": meta["restored"] if cmd == "restore" else "(확인만)",
                          "sha256": got[:12], "match": ok}, ensure_ascii=False))
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "restore"))
