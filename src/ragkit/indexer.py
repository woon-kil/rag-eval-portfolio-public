"""설정 해시(index_hash)별 인덱스 빌더.

1) prepare: 수집 목록(manifest)의 문서를 설정 파서 체인으로 파싱 → 청킹 → data/index/<hash>/chunks.jsonl, manifest.json
   (DB·GPU 없이 어디서나 실행. 같은 설정·코드면 파일이 바이트 단위로 같다)
2) load: chunks.jsonl을 임베딩해 PostgreSQL(pgvector) 청크 테이블 chunks_<hash>에 적재(P620)
   - 임베딩은 embedding_cache(본문 sha256 + 모델)에 있으면 재사용, 없을 때만 계산 → 다시 지어도 같은 벡터
   - BM25용 토큰은 Kiwi 형태소(명사·동사·형용사 어간·외국어·숫자)를 공백으로 이은 문자열
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path

from . import pii
from .chunking import Chunk, chunk_document, flatten_tables
from .config import corpus_doc_ids, index_hash
from .store import chunk_table_name, create_index_tables_sql

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "data" / "manifests" / "lawgo.csv"
FILES = ROOT / "data" / "raw" / "lawgo" / "files"
INDEX_DIR = ROOT / "data" / "index"


def manifest_rows(path: Path = MANIFEST) -> list[dict]:
    """색인 대상: 중복(dup_of)·제외(exclude)가 아닌 문서. doc_id 순서로 고정."""
    rows = [r for r in csv.DictReader(path.open(encoding="utf-8")) if not r.get("dup_of") and not r.get("exclude")]
    return sorted(rows, key=lambda r: r["doc_id"])


REVISION_ATTACHMENT = re.compile(r"신구\s*대조|신구\s*비교|개정\s*이유|(전부|일부)\s*개정\s*규정")
# I-082: 같은 규정(rule seq)에 본문 파일이 둘 이상이면 옛 판·개정문이 섞인 것(별표·별지·서식 첨부는 허용)
ATTACHMENT_FILE = re.compile(r"별표|별지|서식")


REVISION_TABLE_HEAD = re.compile(r"^\|\s*현\s*행\s*(\(.*?\))?\s*\|\s*개\s*정")


def strip_revision_tables(md: str) -> tuple[str, int]:
    """I-077: 신구대조표(머리 행이 '현 행 | 개 정…'인 표)를 지운다. 왼쪽 칸이 직전 판 조문이라 옛 판 청크가 된다.
    parser.drop_revision_tables 설정으로만 켠다(설정이 index_hash에 들어가 v1 색인 해시는 그대로)."""
    out, removed, lines, i = [], 0, md.split("\n"), 0
    while i < len(lines):
        if lines[i].lstrip().startswith("|") and REVISION_TABLE_HEAD.match(lines[i].strip()):
            j = i
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                j += 1
            removed += 1
            i = j
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out), removed


def corpus_rows(cfg: dict, manifest: Path = MANIFEST) -> list[dict]:
    """설정의 코퍼스 목록에 든 문서만(목록 순서 = doc_id 정렬). 목록의 문서가 매니페스트에 없거나
    중복·제외로 표시돼 있으면 멈춘다(조용히 줄어드는 코퍼스 방지)."""
    want = corpus_doc_ids(cfg)
    # v2: corpus.manifests로 수집 목록 여러 개를 합친다(v1 lawgo.csv + v2 lawgo_v2.csv). 없으면 기본 매니페스트 하나.
    paths = [ROOT / p for p in cfg.get("corpus", {}).get("manifests", [])] or [manifest]
    rows = {}
    for p in paths:
        for r in manifest_rows(p):
            if r["doc_id"] in rows:
                raise ValueError(f"매니페스트끼리 doc_id가 겹침: {r['doc_id']}")
            rows[r["doc_id"]] = r
    missing = [d for d in want if d not in rows]
    if missing:
        raise ValueError(f"코퍼스 목록의 문서가 매니페스트(색인 대상)에 없음: {missing[:5]} 외 {max(0, len(missing) - 5)}건")
    # I-077: '개정이유 및 신구대조표' 첨부는 직전 판 조문을 담고 있어 코퍼스에 넣지 않는다(개정 추적 원천으로만 쓴다)
    old_text = [d for d in want if REVISION_ATTACHMENT.search(rows[d].get("file_name", ""))]
    if old_text:
        raise ValueError(f"코퍼스 목록에 신구대조·개정이유 첨부가 있음(옛 판 조문, I-077): {old_text[:5]}")
    by_rule: dict[str, list[str]] = {}
    for d in want:
        m = re.match(r"lawgo-(\d+)-\d+$", d)
        if m and not ATTACHMENT_FILE.search(rows[d].get("file_name", "")):
            by_rule.setdefault(m.group(1), []).append(d)
    multi = {k: v for k, v in by_rule.items() if len(v) > 1}
    if multi:
        raise ValueError(f"같은 규정의 본문 파일이 둘 이상(옛 판·개정문 섞임, I-082): {list(multi.values())[:3]}")
    return [rows[d] for d in want]


def prepare(cfg: dict, out_root: Path = INDEX_DIR, files: Path = FILES, manifest: Path = MANIFEST) -> Path:
    from .parsers import build_adapters, parse_with_fallback

    h = index_hash(cfg)
    out = out_root / h
    out.mkdir(parents=True, exist_ok=True)
    adapters = build_adapters(cfg["parser"]["chain"])
    chunks: list[Chunk] = []
    docs = []
    for r in corpus_rows(cfg, manifest):
        res = parse_with_fallback(files / f"{r['doc_id']}.{r['ext']}", r["doc_id"], adapters)
        md = res.document.to_markdown() if res.document else ""
        md, pii_hits = pii.mask(md)            # 청킹 전 PII 마스킹(R-064). 원문 값은 기록하지 않는다
        rev_tables = 0
        if cfg["parser"].get("drop_revision_tables"):   # I-077: 신구대조표 제거(옛 판 조문)
            md, rev_tables = strip_revision_tables(md)
        if cfg["parser"].get("flatten_tables"):  # E1 참고 행: 표 구조를 지운 '단순 텍스트 추출'(R-081)
            md = flatten_tables(md)
        cs = chunk_document(r["doc_id"], md, cfg, title=f"{r['org']} {r['title']}") if md else []
        chunks += cs
        docs.append({"doc_id": r["doc_id"], "status": res.status.value, "parser": res.document.parser if res.document else None,
                     "chars": len(md), "chunks": len(cs), "revision_tables_removed": rev_tables,
                     "pii": {k: sum(h.kind == k for h in pii_hits) for k in sorted({h.kind for h in pii_hits})}})
    with (out / "chunks.jsonl").open("w", encoding="utf-8") as f:
        for c in chunks:
            f.write(json.dumps({"chunk_id": c.chunk_id, "doc_id": c.doc_id, "ord": c.ord, "text": c.text, "meta": c.meta},
                               ensure_ascii=False) + "\n")
    sha = hashlib.sha256((out / "chunks.jsonl").read_bytes()).hexdigest()
    (out / "manifest.json").write_text(json.dumps({
        "index_hash": h, "docs": len(docs), "chunks": len(chunks), "chunks_sha256": sha, "pii_version": pii.PII_VERSION,
        "pii_total": {k: sum(d["pii"].get(k, 0) for d in docs) for k in sorted({k for d in docs for k in d["pii"]})},
        "failed_docs": [d["doc_id"] for d in docs if d["status"] == "failed"],
        "config": {k: cfg[k] for k in ("parser", "chunking", "embedding", "corpus")}, "per_doc": docs,
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return out


def read_chunks(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.open(encoding="utf-8")]


def text_sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


_KIWI = None


def _kiwi():
    """Kiwi는 만들 때 사전을 읽느라 약 1.5초 걸린다 → 프로세스에서 한 번만 만든다(I-053). 토큰 결과는 같다."""
    global _KIWI
    if _KIWI is None:
        from kiwipiepy import Kiwi
        _KIWI = Kiwi()
    return _KIWI


def bm25_tokens(texts: list[str]) -> list[str]:
    kiwi = _kiwi()
    keep = ("NN", "VV", "VA", "SL", "SN", "XR")
    return [" ".join(t.form for t in kiwi.tokenize(x) if t.tag.startswith(keep)) for x in texts]


def download_model(model_name: str, revision: str | None = None) -> str:
    """모델을 Hugging Face에서 받아 로컬 캐시에 둔다(사람 승인 후 한 번). 받은 커밋 해시를 돌려준다.
    revision(커밋 해시)을 주면 그 스냅샷을 받는다(재현용, P4).
    캐시에 이미 있으면 네트워크에 묻지 않는다(I-060: 온라인 호출이 캐시에 파일 목록을 남기면
    다른 프로그램의 오프라인 로딩이 '불완전 스냅샷'으로 실패할 수 있다)."""
    try:
        return local_model(model_name, revision)[1]
    except RuntimeError:
        pass
    from huggingface_hub import snapshot_download
    # sentence-transformers가 쓰지 않는 ONNX 사본·이미지는 받지 않는다(bge-m3 onnx/ 약 2.3GB)
    skip = ["onnx/*", "*.onnx", "*.onnx_data", "imgs/*", "*.jpg", "*.png"]
    return Path(snapshot_download(model_name, revision=revision, ignore_patterns=skip)).name


def hf_cache_dir() -> Path:
    """Hugging Face 허브 캐시 위치(huggingface_hub와 같은 규칙: HF_HUB_CACHE > HF_HOME/hub > ~/.cache/huggingface/hub)."""
    import os
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"]).expanduser()
    home = os.environ.get("HF_HOME") or os.path.join(os.environ.get("XDG_CACHE_HOME", "~/.cache"), "huggingface")
    return Path(home).expanduser() / "hub"


def local_model(model_name: str, revision: str | None = None) -> tuple[str, str]:
    """로컬 캐시에 있는 모델 경로와 커밋 해시. 없으면 download_model을 먼저 실행하라고 알린다.
    revision(커밋 해시)을 주면 그 스냅샷을 쓴다(캐시에 refs/main이 없을 때도 찾음).

    I-060: snapshot_download(local_files_only=True)는 huggingface_hub 2.5부터 저장소의 모든 파일이
    캐시에 없으면 실패한다(ONNX 사본을 받지 않은 스냅샷도 '불완전'). 그래서 캐시 디렉터리에서 스냅샷을
    직접 찾고, 모델을 읽는 데 필요한 config.json만 확인한다. 버전과 무관하게 같은 스냅샷을 고른다."""
    repo = hf_cache_dir() / ("models--" + model_name.replace("/", "--"))
    main = repo / "refs" / "main"
    rev = revision or (main.read_text().strip() if main.exists() else "")
    snap = repo / "snapshots" / rev if rev else None
    if snap is None or not (snap / "config.json").exists():
        raise RuntimeError(f"{model_name}이 로컬에 없음: scripts/build_index.py download-model 먼저 실행")
    return str(snap), rev


def embed(texts: list[str], model_name: str, device: str, max_seq_len: int, batch_size: int = 32,
          revision: str | None = None) -> list:
    """로컬 캐시의 모델로만 임베딩한다(오프라인).

    온라인으로 읽으면 transformers가 .bin 가중치(bge-m3)의 safetensors 변환을 확인하는 비데몬 스레드
    (Thread-auto_conversion)를 띄워, 임베딩이 끝나도 프로세스가 종료되지 않고 GPU 메모리를 잡고 있었다(I-036).
    오프라인이면 그 스레드가 생기지 않고, 늘 같은 커밋의 모델을 쓴다."""
    import numpy as np
    model = load_encoder(model_name, device, max_seq_len, revision)
    vecs = model.encode(texts, batch_size=batch_size, normalize_embeddings=True, show_progress_bar=False)
    return [np.asarray(v, dtype=np.float32) for v in vecs]


def load_encoder(model_name: str, device: str, max_seq_len: int, revision: str | None = None):
    """오프라인으로 로컬 스냅샷을 읽은 SentenceTransformer(I-036). 색인과 질의가 같은 로더를 쓴다."""
    import os
    os.environ["HF_HUB_OFFLINE"] = "1"
    from sentence_transformers import SentenceTransformer
    path, _ = local_model(model_name, revision)   # revision: 설정 embedding.revision(커밋 고정, 없으면 캐시의 main)
    model = SentenceTransformer(path, device=device)
    model.max_seq_length = max_seq_len
    return model


def load(cfg: dict, dsn: str, out_root: Path = INDEX_DIR, manifest: Path = MANIFEST) -> dict:
    import psycopg
    from pgvector.psycopg import register_vector

    h = index_hash(cfg)
    chunks = read_chunks(out_root / h / "chunks.jsonl")
    e = cfg["embedding"]
    _, revision = local_model(e["model"], e.get("revision"))
    stats = {"index_hash": h, "chunks": len(chunks), "embedded_now": 0, "from_cache": 0, "model_revision": revision}
    with psycopg.connect(dsn, autocommit=False) as conn:
        register_vector(conn)
        cur = conn.cursor()
        for r in corpus_rows(cfg, manifest):
            cur.execute("""INSERT INTO documents (doc_id, org, title, source_url, file_sha256, file_ext, license_note)
                           VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (doc_id) DO NOTHING""",
                        (r["doc_id"], r["org"], r["title"], r["source_url"], r["sha256"], "." + r["ext"], r["license_basis"]))
        shas = [text_sha(c["text"]) for c in chunks]
        cur.execute("SELECT text_sha256, embedding FROM embedding_cache WHERE model = %s AND text_sha256 = ANY(%s)",
                    (e["model"], list(set(shas))))
        cache = {s: v for s, v in cur.fetchall()}
        missing = sorted({s: c["text"] for s, c in zip(shas, chunks) if s not in cache}.items())
        if missing:
            vecs = embed([t for _, t in missing], e["model"], e.get("device", "cuda"), int(e["max_seq_len"]),
                         revision=e.get("revision"))
            for (s, _), v in zip(missing, vecs):
                cur.execute("INSERT INTO embedding_cache (text_sha256, model, embedding) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                            (s, e["model"], v))
                cache[s] = v
        stats["embedded_now"] = len(missing)
        stats["from_cache"] = len(set(shas)) - len(missing)
        t = chunk_table_name(h)
        cur.execute(f"DROP TABLE IF EXISTS {t}")
        cur.execute("DELETE FROM index_versions WHERE index_hash = %s", (h,))
        cur.execute(create_index_tables_sql(h, dim=int(e["dim"])))
        cur.execute("UPDATE index_versions SET config = %s WHERE index_hash = %s",
                    (json.dumps({**{k: cfg[k] for k in ("parser", "chunking", "embedding", "corpus")},
                                 "embedding_model_revision": revision}, ensure_ascii=False), h))
        toks = bm25_tokens([c["text"] for c in chunks])
        with cur.copy(f"COPY {t} (chunk_id, doc_id, ord, text, meta, embedding, bm25_tokens) FROM STDIN") as cp:
            for c, s, tk in zip(chunks, shas, toks):
                cp.write_row((c["chunk_id"], c["doc_id"], c["ord"], c["text"], json.dumps(c["meta"]), cache[s], tk))
        conn.commit()
        cur.execute(f"SELECT count(*) FROM {t}")
        stats["rows"] = cur.fetchone()[0]
    return stats


# I-070·P-008: pyhwp가 UTF-16 글자 하나를 못 풀면 문서 전체를 버리는 문제. 그 글자만 U+FFFD로 바꿔 계속 읽는
# 대체 파서. 설정의 parser.chain에 'hwp5txt-lenient'를 넣을 때만 쓰인다(체인 이름이 index_hash에 들어가므로
# 이 설정을 쓰지 않는 v1 색인 해시는 그대로). 다른 파서가 모두 실패한 파일에만 닿도록 체인 맨 끝에 둔다.
_LENIENT_SNIPPET = (
    "import sys, hwp5.dataio as D\n"
    "D.decode_utf16le_with_hypua = lambda b: b.decode('utf-16le', 'replace')\n"
    "from hwp5.hwp5txt import main\n"
    "sys.argv = ['hwp5txt', sys.argv[1]]\n"
    "main()\n"
)


class LenientHwp5TxtParser:
    name = "hwp5txt-lenient"
    extensions = (".hwp",)

    def parse(self, path: Path, doc_id: str):
        import subprocess
        import sys
        from .parsers import Block, BlockType, ParsedDocument
        out = subprocess.run([sys.executable, "-c", _LENIENT_SNIPPET, str(path)], capture_output=True,
                             text=True, timeout=120, check=True).stdout
        doc = ParsedDocument(doc_id=doc_id, source_path=str(path), parser=self.name)
        for para in (p.strip() for p in out.split("\n")):
            if para:
                doc.blocks.append(Block(BlockType.PARAGRAPH, para))
        return doc


def _register_lenient() -> None:
    from .parsers import REGISTRY
    REGISTRY.setdefault(LenientHwp5TxtParser.name, LenientHwp5TxtParser)


_register_lenient()
