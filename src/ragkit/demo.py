"""라이브 데모(P4): 질문 → 최종 설정 E4 검색 → qwen 답 + 출처(기관·규정명·조문 위치, PDF는 페이지).

    .venv/bin/python -m ragkit.demo [--config configs/exp_e4_rerank.yaml] [--port 8770]

설계
- 측정한 인덱스·프롬프트를 그대로 쓴다(검색 E4 상위 keep 5, generation.py의 고정 프롬프트·문맥 예산).
- 출처: 청크 머리글 `[기관 규정명 > 장 > 조]`에서 조문 위치를 꺼낸다. HWP/HWPX에는 페이지가 없다(R-102).
  PDF는 시작할 때 원본의 페이지별 글자와 청크 본문을 대조해 페이지를 찾는다(인덱스는 바꾸지 않음).
- 공용 GPU(P620, 24GB): 질의 임베딩(bge-m3)은 CPU(질문 하나 약 0.3초), 리랭커는 GPU(약 3.2GB, 20쌍 0.4초)에 둔다.
  qwen3.6:27b(약 18.6GB)와 함께 올라간다. 리랭커를 CPU에 두면 질문마다 약 10.5초 걸렸다(첫 시험).
  둘 다 GPU에 두면 약 5.2GB라 qwen 판단 기준(GEN_GPU_MIB)을 못 넘겨 생성이 막혔다. 검색 모델은 IDLE_UNLOAD초 동안 질문이 없으면 내리고,
  생성 모델은 Ollama keep_alive로 짧게 유지한다. 올릴 GPU 메모리가 모자라면 생성 없이 검색 결과와 출처만 돌려준다.
- 공개 주소 대비: 질문 길이 제한, IP별 분당 요청 제한, 한 번에 한 질문(잠금).
"""
from __future__ import annotations

import argparse
import json
import sys
import traceback
import re
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "site" / "demo"
MAX_QUESTION = 300
RATE_PER_MIN = 6
IDLE_UNLOAD = 600            # 초. 검색 모델을 내리는 유휴 시간
GEN_KEEP_ALIVE = "5m"        # 생성 모델 유지 시간(공용 GPU)
RERANK_GPU_MIB = 3500        # 리랭커를 GPU에 올릴 때 필요한 빈 메모리(측정 3,160MiB)
GEN_GPU_MIB = 19000          # qwen3.6:27b를 올릴 때 필요한 빈 메모리(측정 18,578MiB, num_ctx 8192)
KEEP = 5                     # 생성에 넘기는 상위 청크 수(= Recall@5 범위, E4와 같음)

# ---------- 코드 판 고정 (P-020) ----------
# 질문 처리 중에 처음 읽는 모듈이 있으면, 서버가 떠 있는 동안 git pull로 바뀐 새 파일을 읽어
# 메모리의 옛 모듈과 섞인다(12-03: runner 새 판이 옛 metrics에서 함수를 못 찾아 질문마다 오류).
# 시작할 때 ragkit 모듈을 전부 읽어 두면 실행 중 코드는 시작 시점 한 판으로 고정된다.

def preload_ragkit() -> list[str]:
    """ragkit 하위 모듈을 모두 import한다. 읽지 못한 모듈 이름(사유)을 돌려준다(서버는 계속 뜬다)."""
    import importlib
    import pkgutil
    import ragkit
    failed = []
    for m in pkgutil.walk_packages(ragkit.__path__, "ragkit."):
        try:
            importlib.import_module(m.name)
        except Exception as exc:   # 선택 의존성이 없는 모듈 등
            failed.append(f"{m.name}({type(exc).__name__})")
    return failed


def git_head(root: Path = ROOT) -> str | None:
    try:
        r = subprocess.run(["git", "rev-parse", "--short=12", "HEAD"], cwd=root, capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or None if r.returncode == 0 else None
    except Exception:
        return None


def code_changed(a: str, b: str, root: Path = ROOT) -> bool:
    """두 커밋 사이에 데모가 읽는 코드·설정(src/, configs/)이 바뀌었나. 확인 못 하면 바뀐 것으로 본다."""
    try:
        r = subprocess.run(["git", "diff", "--quiet", a, b, "--", "src", "configs"], cwd=root,
                           capture_output=True, timeout=10)
        return r.returncode != 0
    except (OSError, subprocess.SubprocessError):
        return True


def code_status(started: str | None, now: str | None, changed=None) -> dict:
    """서버가 시작할 때의 커밋과 지금 저장소 커밋. 그 사이 코드·설정이 바뀌었으면 재시작해야 새 코드가 반영된다.
    문서·기록만 바뀐 커밋(plan/ 등)으로는 재시작을 요구하지 않는다(I-088). changed(a, b) -> bool."""
    differ = bool(started and now and started != now)
    return {"code_commit": started, "repo_commit": now,
            "restart_needed": differ and (changed is None or bool(changed(started, now)))}


_PREFIX = re.compile(r"^\[(.+?)\]\n")
_CITE = re.compile(r"\[(\d{1,2})\]")


# ---------- 출처 (순수 함수, 테스트 대상) ----------

def chunk_location(text: str) -> str:
    """청크 머리글 '[기관 규정명 > 장 > 조]'에서 '장 > 조' 부분. 머리글만 있고 위치가 없으면 ''."""
    m = _PREFIX.match(text)
    if not m:
        return ""
    parts = [p.strip() for p in m.group(1).split(" > ")]
    return " > ".join(parts[1:])


def location_label(text: str) -> str:
    """화면에 보일 위치. 청크가 머리글의 장·조로 시작하지 않으면(문서 첫머리나 앞 조문 끝에서 시작)
    그 조문을 '포함'한다고 적는다. 머리글은 청크 안의 조문을 가리킬 뿐 시작점이 아니기 때문(I-067)."""
    loc = chunk_location(text)
    if not loc:
        return ""
    first = next((l.strip() for l in chunk_body(text).splitlines() if l.strip()), "")
    squash = lambda s: re.sub(r"\s+", "", s)
    parts = [squash(x) for x in loc.split(" > ")]
    return loc if any(squash(first).startswith(x) for x in parts) else f"{loc} 포함"


def chunk_body(text: str) -> str:
    return _PREFIX.sub("", text, count=1)


def cited_numbers(answer: str, n_ctx: int) -> list[int]:
    """답에 붙은 [n] 중 문맥 범위(1..n_ctx) 안의 번호, 처음 나온 순서."""
    out: list[int] = []
    for m in _CITE.finditer(answer):
        k = int(m.group(1))
        if 1 <= k <= n_ctx and k not in out:
            out.append(k)
    return out


def norm(s: str) -> str:
    """페이지 대조용: 공백·표 기호·문장부호를 지운다(파서와 PDF 글자 순서의 작은 차이를 견디려고)."""
    return re.sub(r"[\s|\-:·•※○●◦□■▪,.()（）\[\]「」『』<>〈〉\"'“”‘’]", "", s)


def find_pages(body: str, pages: list[str], probe: int = 16) -> tuple[int, int] | None:
    """청크 본문이 있는 (시작, 끝) 페이지(1부터). pages는 norm()한 페이지별 글자.
    본문 처음부터 끝까지 다섯 곳에서 probe자씩 떼어 찾는다(페이지 경계에 걸친 조각은 못 찾고 넘어감).
    하나도 못 찾으면 None."""
    b = norm(body)
    if len(b) < 8:
        return None
    probe = min(probe, len(b))
    last = max(0, len(b) - probe)
    offs = sorted({round(last * i / 4) for i in range(5)})
    hits = []
    for o in offs:
        piece = b[o:o + probe]
        for i, p in enumerate(pages, start=1):
            if piece in p:
                hits.append(i)
                break
    if not hits:
        return None
    return min(hits), max(hits)


def page_label(span: tuple[int, int] | None) -> str:
    if not span:
        return ""
    a, b = span
    return f"{a}쪽" if a == b else f"{a}~{b}쪽"


def build_page_map(chunks: list[dict], docs: dict[str, dict], files: Path) -> tuple[dict[str, tuple[int, int]], dict]:
    """PDF 문서 청크의 페이지. 반환: (chunk_id → (시작, 끝)), 집계."""
    import pymupdf
    by_doc: dict[str, list[dict]] = {}
    for c in chunks:
        if docs.get(c["doc_id"], {}).get("ext") == "pdf":
            by_doc.setdefault(c["doc_id"], []).append(c)
    out: dict[str, tuple[int, int]] = {}
    total = 0
    for doc_id, cs in by_doc.items():
        with pymupdf.open(files / f"{doc_id}.pdf") as pdf:
            pages = [norm(p.get_text()) for p in pdf]
        for c in cs:
            total += 1
            span = find_pages(chunk_body(c["text"]), pages)
            if span:
                out[c["chunk_id"]] = span
    return out, {"pdf_docs": len(by_doc), "pdf_chunks": total, "with_page": len(out)}


# ---------- GPU·모델 ----------

def gpu_free_mib() -> int | None:
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=10)
        return int(r.stdout.split()[0])
    except Exception:
        return None


class Engine:
    def __init__(self, config: str, ollama: str = "http://127.0.0.1:11434", rerank_device: str = "auto"):
        from .config import index_hash, load_config
        from .generation import OllamaGenerator
        from .indexer import FILES, INDEX_DIR, manifest_rows
        self.cfg = load_config(ROOT / config)
        self.ollama = ollama
        self.docs = {r["doc_id"]: r for r in manifest_rows()}
        chunks = [json.loads(l) for l in (INDEX_DIR / index_hash(self.cfg) / "chunks.jsonl").open(encoding="utf-8")]
        self.pages, self.page_stats = build_page_map(chunks, self.docs, FILES)
        self.gen = OllamaGenerator(self.cfg["generation"], host=ollama)
        self.retriever = None
        self.rerank_device = rerank_device   # auto | cpu | cuda (임베딩은 늘 CPU)
        self.last_used = 0.0
        self.lock = threading.Lock()
        threading.Thread(target=self._idle_unload, daemon=True).start()

    def titles(self) -> dict[str, str]:
        return {d: f"{r['org']} {r['title']}" for d, r in self.docs.items()}

    def _ensure_retriever(self) -> None:
        if self.retriever is not None:
            return
        from .runner import build_retriever
        device = self.rerank_device
        if device == "auto":
            free = gpu_free_mib()
            device = "cuda" if free is not None and free >= RERANK_GPU_MIB else "cpu"
        # 설정은 그대로 둔다(index_hash 유지). 장치만 따로 준다
        self.retriever = build_retriever(self.cfg, ROOT, device="cpu", rerank_device=device)
        self.retriever_device = f"embed cpu · rerank {device}"

    def _unload_retriever(self) -> None:
        r, self.retriever = self.retriever, None
        if r is not None and hasattr(r, "close"):
            r.close()
        del r
        try:
            import gc
            import torch
            gc.collect()
            torch.cuda.empty_cache()
        except Exception:
            pass

    def _idle_unload(self) -> None:
        while True:
            time.sleep(30)
            if self.retriever is not None and time.time() - self.last_used > IDLE_UNLOAD and self.lock.acquire(blocking=False):
                try:
                    self._unload_retriever()
                finally:
                    self.lock.release()

    def _gen_loaded(self) -> bool:
        try:
            with urllib.request.urlopen(self.ollama + "/api/ps", timeout=10) as r:
                return any(m.get("name") == self.gen.model for m in json.loads(r.read()).get("models", []))
        except Exception:
            return False

    def ask(self, question: str) -> dict:
        from .generation import build_context
        t0 = time.time()
        self._ensure_retriever()
        top = self.retriever.search(question, KEEP)
        t1 = time.time()
        context, used = build_context(top, self.titles(), int(self.cfg["generation"]["context_token_budget"]))
        by_id = {c.chunk_id: c for c in top}
        sources = []
        for n, cid in enumerate(used, start=1):
            c = by_id[cid]
            d = self.docs[c.doc_id]
            sources.append({"n": n, "org": d["org"], "title": d["title"], "ext": d["ext"],
                            "location": location_label(c.text), "page": page_label(self.pages.get(cid)),
                            "url": d["page_url"], "snippet": chunk_body(c.text)[:400]})
        free = gpu_free_mib()
        mode, answer, gen_ms = "answer", "", 0.0
        if self._gen_loaded() or (free is not None and free >= GEN_GPU_MIB):
            g = self.gen.generate(question, context, keep_alive=GEN_KEEP_ALIVE)
            answer, gen_ms = g.answer, g.total_ms
        else:
            mode = "retrieval_only"   # 공용 GPU가 다른 작업으로 차 있음: 생성 없이 출처만
        self.last_used = time.time()
        cited = cited_numbers(answer, len(sources))
        for s in sources:
            s["cited"] = s["n"] in cited
        return {"mode": mode, "answer": answer, "sources": sources, "retrieval_device": self.retriever_device,
                "ms": {"retrieval": round((t1 - t0) * 1000), "generation": round(gen_ms)}}


# ---------- HTTP ----------

class RateLimiter:
    def __init__(self, per_min: int = RATE_PER_MIN):
        self.per_min, self.hits = per_min, {}

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        q = [t for t in self.hits.get(key, []) if now - t < 60]
        ok = len(q) < self.per_min
        if ok:
            q.append(now)
        self.hits[key] = q
        return ok


def make_handler(engine: Engine, limiter: RateLimiter):
    class H(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj: dict) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def log_message(self, fmt, *args):   # 질문 내용은 로그에 남기지 않는다
            pass

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/health":
                self._json(200, {"ok": True, "pages": engine.page_stats, "retriever_loaded": engine.retriever is not None,
                                 "generator_loaded": engine._gen_loaded(),
                                 **code_status(getattr(engine, "code_commit", None), git_head(), code_changed)})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/api/ask":
                return self._json(404, {"error": "not found"})
            ip = self.headers.get("CF-Connecting-IP") or self.client_address[0]
            if not limiter.allow(ip):
                return self._json(429, {"error": "질문이 너무 잦습니다. 1분 뒤 다시 시도해 주세요."})
            try:
                n = int(self.headers.get("Content-Length", "0"))
                q = str(json.loads(self.rfile.read(min(n, 4096)) or b"{}").get("question", "")).strip()
            except (ValueError, json.JSONDecodeError):
                return self._json(400, {"error": "잘못된 요청"})
            if not q or len(q) > MAX_QUESTION:
                return self._json(400, {"error": f"질문은 1~{MAX_QUESTION}자로 입력해 주세요."})
            if not engine.lock.acquire(timeout=90):
                return self._json(503, {"error": "다른 질문을 처리 중입니다. 잠시 뒤 다시 시도해 주세요."})
            try:
                self._json(200, engine.ask(q))
            except Exception:
                traceback.print_exc(file=sys.stderr)   # 질문은 남기지 않고 오류만
                self._json(500, {"error": "처리 중 오류가 났습니다."})
            finally:
                engine.lock.release()
    return H


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="RAG 라이브 데모")
    ap.add_argument("--config", default="configs/exp_e4_rerank.yaml")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8770)
    ap.add_argument("--rerank-device", choices=["auto", "cpu", "cuda"], default="auto")
    a = ap.parse_args(argv)
    commit = git_head()
    failed = preload_ragkit()   # P-020: 이 시점의 코드로 고정
    engine = Engine(a.config, rerank_device=a.rerank_device)
    engine.code_commit = commit
    print(json.dumps({"listen": f"{a.host}:{a.port}", "pages": engine.page_stats, "code_commit": commit,
                      "preload_failed": failed}, ensure_ascii=False), flush=True)
    srv = ThreadingHTTPServer((a.host, a.port), make_handler(engine, RateLimiter()))
    try:
        srv.serve_forever()
    finally:
        engine._unload_retriever()
        try:
            engine.gen.unload()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
