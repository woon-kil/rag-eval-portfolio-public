"""검색기 인터페이스와 RRF 융합.

실제 구현(pgvector 벡터 검색, Kiwi 토큰화 BM25, Cross-Encoder 리랭커)은 이 인터페이스를 따른다.
InMemoryLexicalRetriever는 DB·GPU 없이 파이프라인 전체를 검증하기 위한 스모크 테스트용이다.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Protocol, Sequence

from .metrics import RetrievedChunk


class Retriever(Protocol):
    name: str

    def search(self, query: str, k: int, exclude: Sequence[str] = ()) -> list[RetrievedChunk]: ...


# exclude: 이 질문을 평가할 때만 검색에서 뺄 문서 ID(P-018 참조 대상 없음). 색인을 바꾸지 않고
# 검색 단계에서 빼므로 다른 문항에는 영향이 없다. 빈 값이면 동작이 이전과 완전히 같다.


def search_excluding(r: Retriever, query: str, k: int, exclude: Sequence[str] = ()) -> list[RetrievedChunk]:
    """exclude가 비면 예전 호출 그대로(search(query, k)) — exclude를 모르는 검색기도 계속 쓸 수 있다."""
    return r.search(query, k, tuple(exclude)) if exclude else r.search(query, k)


def rrf_fuse(rankings: Sequence[Sequence[RetrievedChunk]], k: int = 60, top_n: int = 50) -> list[RetrievedChunk]:
    """Reciprocal Rank Fusion. 점수 스케일이 다른 검색기도 순위만으로 합친다."""
    scores: dict[str, float] = {}
    by_id: dict[str, RetrievedChunk] = {}
    for ranking in rankings:
        for rank, chunk in enumerate(ranking, start=1):
            scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0.0) + 1.0 / (k + rank)
            by_id.setdefault(chunk.chunk_id, chunk)
    ordered = sorted(scores, key=lambda cid: (-scores[cid], cid))[:top_n]   # 동점은 chunk_id로(재현성)
    return [RetrievedChunk(cid, by_id[cid].doc_id, by_id[cid].text, scores[cid]) for cid in ordered]


def _tok(text: str) -> list[str]:
    return re.findall(r"[가-힣A-Za-z0-9]{2,}", text.lower())


class InMemoryLexicalRetriever:
    """BM25 근사 검색기(스모크 테스트용). 한국어 형태소 분석은 하지 않는다."""

    name = "inmemory-bm25"

    def __init__(self, chunks: Sequence[RetrievedChunk], k1: float = 1.2, b: float = 0.75):
        self.chunks = list(chunks)
        self.k1, self.b = k1, b
        self.docs = [Counter(_tok(c.text)) for c in self.chunks]
        self.lens = [sum(d.values()) for d in self.docs]
        self.avg = (sum(self.lens) / len(self.lens)) if self.lens else 0.0
        df: Counter = Counter()
        for d in self.docs:
            df.update(d.keys())
        n = len(self.docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def search(self, query: str, k: int, exclude: Sequence[str] = ()) -> list[RetrievedChunk]:
        q = _tok(query)
        skip = set(exclude)
        scored = []
        for i, d in enumerate(self.docs):
            if self.chunks[i].doc_id in skip:
                continue
            s = 0.0
            for t in q:
                tf = d.get(t, 0)
                if tf:
                    s += self.idf[t] * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * self.lens[i] / (self.avg or 1)))
            if s > 0:
                scored.append((s, i))
        scored.sort(reverse=True)
        return [RetrievedChunk(self.chunks[i].chunk_id, self.chunks[i].doc_id, self.chunks[i].text, s) for s, i in scored[:k]]


class PgVectorRetriever:
    """pgvector 코사인 거리 검색(E0).

    정확 검색(전수 스캔)으로 한다: ORDER BY 거리, chunk_id. HNSW 근사 검색은 결과가 인덱스 구성에
    따라 달라질 수 있고, 같은 거리일 때 순서도 정해지지 않는다. 기준3(같은 설정 2회 실행 시 검색 지표
    완전히 같음)을 지키려고 동점은 chunk_id로 끊는다. 코퍼스가 수천 청크라 전수 스캔으로 충분하다.
    질의는 한 건씩(배치 1) 임베딩한다: 배치 구성에 따라 GPU 결과가 달라지는 것(I-037)을 피한다.
    """

    name = "pgvector-exact"

    def __init__(self, dsn: str, index_hash: str, encode, connect=None):
        from .store import chunk_table_name
        self.table = chunk_table_name(index_hash)
        self.encode = encode            # str -> 정규화된 float32 벡터
        if connect is None:
            import psycopg
            from pgvector.psycopg import register_vector
            self.conn = psycopg.connect(dsn, autocommit=True)
            register_vector(self.conn)
        else:
            self.conn = connect()
        self.query_vectors: dict[str, str] = {}   # 질문 → 벡터 sha256(재현 확인용)

    def search(self, query: str, k: int, exclude: Sequence[str] = ()) -> list[RetrievedChunk]:
        import hashlib
        import numpy as np
        v = np.asarray(self.encode(query), dtype=np.float32)
        self.query_vectors[query] = hashlib.sha256(v.tobytes()).hexdigest()[:16]
        cur = self.conn.cursor()
        # MATERIALIZED: 그냥 ORDER BY d, chunk_id로 쓰면 플래너가 HNSW 인덱스 스캔 + 증분 정렬을 골라
        # 근사 결과가 나온다(I-038, EXPLAIN으로 확인). CTE로 전수 거리 계산을 강제한다.
        if exclude:
            cur.execute(f"WITH s AS MATERIALIZED (SELECT chunk_id, doc_id, text, embedding <=> %s AS d FROM {self.table} "
                        f"WHERE doc_id <> ALL(%s)) "
                        f"SELECT chunk_id, doc_id, text, d FROM s ORDER BY d, chunk_id LIMIT %s", (v, sorted(exclude), k))
        else:
            cur.execute(f"WITH s AS MATERIALIZED (SELECT chunk_id, doc_id, text, embedding <=> %s AS d FROM {self.table}) "
                        f"SELECT chunk_id, doc_id, text, d FROM s ORDER BY d, chunk_id LIMIT %s", (v, k))
        return [RetrievedChunk(cid, did, text, 1.0 - float(d)) for cid, did, text, d in cur.fetchall()]

    def close(self) -> None:
        self.conn.close()


class BM25Index:
    """Okapi BM25(k1, b). 문서는 이미 토큰화된 문자열 목록. 동점은 chunk_id 순으로 끊어 결과가 늘 같다."""

    def __init__(self, ids: Sequence[str], tokens: Sequence[Sequence[str]], k1: float = 1.2, b: float = 0.75):
        self.ids = list(ids)
        self.k1, self.b = k1, b
        self.tf = [Counter(t) for t in tokens]
        self.lens = [len(t) for t in tokens]
        self.avg = (sum(self.lens) / len(self.lens)) if self.lens else 0.0
        df: Counter = Counter()
        for d in self.tf:
            df.update(d.keys())
        n = len(self.tf)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.postings: dict[str, list[int]] = {}
        for i, d in enumerate(self.tf):
            for t in d:
                self.postings.setdefault(t, []).append(i)

    def top(self, query_tokens: Sequence[str], k: int, skip: frozenset[int] | set[int] = frozenset()) -> list[tuple[int, float]]:
        scores: dict[int, float] = {}
        for t in dict.fromkeys(query_tokens):           # 질의 안 중복 토큰은 한 번만
            idf = self.idf.get(t)
            if idf is None:
                continue
            for i in self.postings[t]:
                if i in skip:
                    continue
                tf = self.tf[i][t]
                denom = tf + self.k1 * (1 - self.b + self.b * self.lens[i] / (self.avg or 1))
                scores[i] = scores.get(i, 0.0) + idf * tf * (self.k1 + 1) / denom
        return sorted(scores.items(), key=lambda x: (-x[1], self.ids[x[0]]))[:k]


class KiwiBM25Retriever:
    """Kiwi 형태소 토큰(색인 때 bm25_tokens 열에 저장, 명사·동사·형용사·외국어·숫자·어근)으로 BM25(E3).

    Postgres ts_rank는 IDF가 없어 BM25가 아니므로 토큰만 DB에서 읽고 점수는 파이썬에서 계산한다.
    질의도 색인과 같은 함수(indexer.bm25_tokens)로 토큰화한다.
    """

    name = "kiwi-bm25"

    def __init__(self, dsn: str, index_hash: str, tokenize=None, rows=None):
        if rows is None:
            import psycopg
            from .store import chunk_table_name
            with psycopg.connect(dsn) as conn:
                rows = conn.execute(f"SELECT chunk_id, doc_id, text, bm25_tokens FROM {chunk_table_name(index_hash)} "
                                    f"ORDER BY chunk_id").fetchall()
        if tokenize is None:
            from .indexer import bm25_tokens
            tokenize = lambda q: bm25_tokens([q])[0]   # noqa: E731
        self.tokenize = tokenize
        self.meta = [(cid, did, text) for cid, did, text, _ in rows]
        self.index = BM25Index([r[0] for r in rows], [r[3].split() for r in rows])

    def search(self, query: str, k: int, exclude: Sequence[str] = ()) -> list[RetrievedChunk]:
        ex = set(exclude)
        skip = {i for i, m in enumerate(self.meta) if m[1] in ex} if ex else frozenset()
        hits = self.index.top(self.tokenize(query).split(), k, skip)
        return [RetrievedChunk(self.meta[i][0], self.meta[i][1], self.meta[i][2], s) for i, s in hits]


class HybridRetriever:
    """벡터 상위 N + BM25 상위 M을 RRF로 합친다(E3)."""

    name = "hybrid-rrf"

    def __init__(self, vector: Retriever, lexical: Retriever, vector_candidates: int = 50,
                 lexical_candidates: int = 50, rrf_k: int = 60):
        self.vector, self.lexical = vector, lexical
        self.nv, self.nl, self.rrf_k = vector_candidates, lexical_candidates, rrf_k
        self.query_vectors = getattr(vector, "query_vectors", {})

    def search(self, query: str, k: int, exclude: Sequence[str] = ()) -> list[RetrievedChunk]:
        return rrf_fuse([search_excluding(self.vector, query, self.nv, exclude),
                         search_excluding(self.lexical, query, self.nl, exclude)],
                        k=self.rrf_k, top_n=k)

    def close(self) -> None:
        for r in (self.vector, self.lexical):
            if hasattr(r, "close"):
                r.close()


class RerankRetriever:
    """앞 단계 상위 N을 Cross-Encoder로 다시 매겨 순서를 바꾼다(E4). 동점은 chunk_id로.

    score_pairs(query, texts) -> 점수 목록. 질의 하나의 후보를 한 묶음으로 매겨 묶음 구성이 늘 같다(I-037 참고).
    반환은 다시 매긴 순서의 상위 k(평가 top_k). 생성 단계에 넘길 keep(예: 5)은 Recall@5와 같은 범위다.
    """

    name = "rerank"

    def __init__(self, base: Retriever, score_pairs, candidates: int = 20):
        self.base, self.score_pairs, self.n = base, score_pairs, candidates
        self.query_vectors = getattr(base, "query_vectors", {})

    def search(self, query: str, k: int, exclude: Sequence[str] = ()) -> list[RetrievedChunk]:
        cands = search_excluding(self.base, query, self.n, exclude)
        if not cands:
            return []
        scores = self.score_pairs(query, [c.text for c in cands])
        ranked = sorted(zip(cands, scores), key=lambda x: (-float(x[1]), x[0].chunk_id))
        return [RetrievedChunk(c.chunk_id, c.doc_id, c.text, float(s)) for c, s in ranked[:k]]

    def close(self) -> None:
        if hasattr(self.base, "close"):
            self.base.close()


def make_reranker(model_name: str, device: str, max_length: int, revision: str | None = None):
    """오프라인 로컬 스냅샷의 CrossEncoder. (점수 함수, 모델 리비전)을 돌려준다."""
    import os
    os.environ["HF_HUB_OFFLINE"] = "1"
    from sentence_transformers import CrossEncoder
    from .indexer import local_model
    path, revision = local_model(model_name, revision)
    model = CrossEncoder(path, device=device, max_length=max_length)

    def score_pairs(query: str, texts: list[str]):
        return model.predict([(query, t) for t in texts], batch_size=len(texts), show_progress_bar=False)
    return score_pairs, revision


def make_encoder(model_name: str, device: str, max_seq_len: int, revision: str | None = None):
    from .indexer import load_encoder
    model = load_encoder(model_name, device, max_seq_len, revision)

    def encode(q: str):
        return model.encode([q], batch_size=1, normalize_embeddings=True, show_progress_bar=False)[0]
    return encode
