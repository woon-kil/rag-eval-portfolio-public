"""인덱스 버전별 테이블 DDL.

설정 해시(index_hash)마다 별도 테이블을 만들어 실험끼리 인덱스를 덮어쓰지 않는다.
키워드 검색 컬럼은 Kiwi로 미리 토큰화한 문자열을 'simple' 설정의 tsvector로 저장한다
(PostgreSQL 기본 전문검색은 한국어 형태소 분석을 하지 않기 때문).

주의: PostgreSQL의 ts_rank / ts_rank_cd는 BM25가 아니다(IDF가 없다). 이 컬럼은
후보 추출(GIN 인덱스 매칭)에 쓰고, 점수는 P3에서 다음 중 하나로 계산해 비교한다.
  1) 후보 문서에 대해 Python에서 BM25 계산(코퍼스 통계는 색인 시 저장)
  2) BM25를 제공하는 PostgreSQL 확장(예: ParadeDB pg_search) 도입 검토
"""

from __future__ import annotations

import os
import re
from pathlib import Path

_HASH_RE = re.compile(r"^[0-9a-f]{8,64}$")


def chunk_table_name(index_hash: str) -> str:
    if not _HASH_RE.match(index_hash):
        # 테이블 이름에 들어가므로 16진수 해시만 허용한다(SQL 주입 방지).
        raise ValueError(f"index_hash 형식 오류: {index_hash!r}")
    return f"chunks_{index_hash}"


def create_index_tables_sql(index_hash: str, dim: int = 1024, hnsw_m: int = 16, hnsw_ef_construction: int = 64) -> str:
    if not (isinstance(dim, int) and 0 < dim <= 16000):
        raise ValueError("임베딩 차원이 올바르지 않음")
    t = chunk_table_name(index_hash)
    return f"""
CREATE TABLE IF NOT EXISTS {t} (
    chunk_id     TEXT PRIMARY KEY,
    doc_id       TEXT NOT NULL REFERENCES documents(doc_id),
    ord          INT  NOT NULL,
    text         TEXT NOT NULL,
    meta         JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    embedding    vector({dim}) NOT NULL,
    bm25_tokens  TEXT NOT NULL,
    bm25_tsv     tsvector GENERATED ALWAYS AS (to_tsvector('simple', bm25_tokens)) STORED
);
CREATE INDEX IF NOT EXISTS {t}_hnsw ON {t}
    USING hnsw (embedding vector_cosine_ops) WITH (m = {hnsw_m}, ef_construction = {hnsw_ef_construction});
CREATE INDEX IF NOT EXISTS {t}_tsv ON {t} USING gin (bm25_tsv);
CREATE INDEX IF NOT EXISTS {t}_doc ON {t} (doc_id);
INSERT INTO index_versions (index_hash, table_name) VALUES ('{index_hash}', '{t}')
    ON CONFLICT (index_hash) DO NOTHING;
""".strip()


def dsn_from_env(env_file: str | Path) -> str:
    """.env(POSTGRES_DB·POSTGRES_USER·POSTGRES_PASSWORD·POSTGRES_PORT)로 접속 문자열을 만든다. 값은 출력하지 않는다.
    POSTGRES_PORT(기본 5432)는 docker-compose.yml의 호스트 포트와 같은 값이다(I-062: 포트를 고정해 두어 두 번째 DB에 못 붙음)."""
    env = dict(os.environ)
    env_file = Path(env_file)
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    return (f"host=127.0.0.1 port={env.get('POSTGRES_PORT') or '5432'} dbname={env.get('POSTGRES_DB', 'ragkit')} "
            f"user={env.get('POSTGRES_USER', 'ragkit')} password={env['POSTGRES_PASSWORD']}")
