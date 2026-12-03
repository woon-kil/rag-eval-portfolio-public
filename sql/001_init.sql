-- 공통 테이블. 청크 테이블은 index_hash마다 ragkit.store.create_index_tables_sql()로 만든다.
CREATE EXTENSION IF NOT EXISTS vector;

-- 수집한 원본 문서 (manifest)
CREATE TABLE IF NOT EXISTS documents (
    doc_id       TEXT PRIMARY KEY,
    org          TEXT NOT NULL,                 -- 기관명
    title        TEXT NOT NULL,
    doc_type     TEXT,                          -- 규정, 계획서, 보고서 등
    source_url   TEXT NOT NULL,
    file_sha256  TEXT NOT NULL,
    file_ext     TEXT NOT NULL,                 -- .hwp .hwpx .pdf
    license_note TEXT,                          -- 공공누리 유형 등 이용 조건
    pii_masked   BOOLEAN NOT NULL DEFAULT FALSE,
    collected_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 파싱 상태: 실패 문서가 조용히 빠지지 않도록 모든 시도를 기록
CREATE TABLE IF NOT EXISTS parse_status (
    doc_id      TEXT NOT NULL REFERENCES documents(doc_id),
    parser_chain_hash TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('ok', 'fallback', 'failed')),
    parser_used TEXT,
    tried       JSONB NOT NULL,                 -- [[파서명, 결과], ...]
    parsed_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (doc_id, parser_chain_hash)
);

-- 인덱스 버전 목록 (index_hash -> 청크 테이블)
CREATE TABLE IF NOT EXISTS index_versions (
    index_hash  TEXT PRIMARY KEY,
    table_name  TEXT NOT NULL UNIQUE,
    config      JSONB,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 임베딩 캐시: 청크 텍스트가 같으면 재계산하지 않는다
CREATE TABLE IF NOT EXISTS embedding_cache (
    text_sha256 TEXT NOT NULL,
    model       TEXT NOT NULL,
    embedding   vector(1024) NOT NULL,
    PRIMARY KEY (text_sha256, model)
);

-- 실행 기록 (요약만. 질문별 결과는 results/ 파일)
CREATE TABLE IF NOT EXISTS eval_runs (
    run_hash    TEXT NOT NULL,
    split       TEXT NOT NULL CHECK (split IN ('dev', 'test')),
    index_hash  TEXT NOT NULL,
    evalset_sha TEXT NOT NULL,
    summary     JSONB NOT NULL,
    git_commit  TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (run_hash, split)
);
