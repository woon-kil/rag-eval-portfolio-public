"""설정 해시별 인덱스 빌드(R-038).

    .venv/bin/python scripts/build_index.py prepare [--config configs/base.yaml]   # 파싱·청킹(어디서나)
    .venv/bin/python scripts/build_index.py load    [--config configs/base.yaml]   # 임베딩·DB 적재(P620)
    .venv/bin/python scripts/build_index.py all     [--config ...]
    .venv/bin/python scripts/build_index.py download-model [--config ...]   # 임베딩 모델 받기(사람 승인 후, 한 번)

DB 접속 정보는 .env(POSTGRES_DB·POSTGRES_USER·POSTGRES_PASSWORD)에서 읽고 출력하지 않는다.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ragkit import indexer  # noqa: E402
from ragkit.config import load_config  # noqa: E402
from ragkit.store import dsn_from_env  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["prepare", "load", "all", "download-model"])
    ap.add_argument("--config", default=str(ROOT / "configs" / "base.yaml"))
    a = ap.parse_args()
    cfg = load_config(a.config)
    if a.stage == "download-model":
        emb = cfg["embedding"]
        print(emb["model"], indexer.download_model(emb["model"], emb.get("revision")))
        rr = cfg.get("retrieval", {}).get("rerank", {})
        if rr.get("enabled"):   # 리랭커도 설정의 고정 스냅샷으로(P4 재현)
            print(rr["model"], indexer.download_model(rr["model"], rr.get("revision")))
        return 0
    if a.stage in ("prepare", "all"):
        out = indexer.prepare(cfg)
        m = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        print(json.dumps({k: m[k] for k in ("index_hash", "docs", "chunks", "chunks_sha256", "failed_docs")}, ensure_ascii=False))
    if a.stage in ("load", "all"):
        print(json.dumps(indexer.load(cfg, dsn_from_env(ROOT / ".env")), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
