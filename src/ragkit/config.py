"""실험 설정 로딩과 설정 해시.

설계 원칙
- 인덱스에 영향을 주는 설정(파서·청킹·임베딩)만으로 `index_hash`를 만든다.
  이 값이 같으면 같은 인덱스를 재사용하고, 다르면 새 테이블에 적재한다.
- 실험 전체 설정(검색·리랭크·생성·평가셋 버전 포함)으로 `run_hash`를 만든다.
  결과는 run_hash별로 저장해 실험끼리 덮어쓰지 않는다.
- 해시는 키 순서와 무관하게 안정적이어야 한다(canonical JSON).
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import yaml

# 인덱스 내용을 바꾸는 설정 섹션. 여기에 없는 섹션은 index_hash에 영향을 주지 않는다.
INDEX_SECTIONS = ("parser", "chunking", "embedding", "corpus")
ROOT = Path(__file__).resolve().parents[2]


def deep_merge(base: dict, override: dict) -> dict:
    """override를 base 위에 재귀적으로 덮어쓴 새 dict를 반환한다."""
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def load_config(path: str | Path) -> dict:
    """YAML 설정을 읽는다. `extends: <파일>`이 있으면 그 파일 위에 덮어쓴다."""
    path = Path(path)
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    parent = data.pop("extends", None)
    if parent:
        base = load_config(path.parent / parent)
        data = deep_merge(base, data)
    return data


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _sha(obj: Any, length: int = 12) -> str:
    return hashlib.sha256(_canonical(obj).encode("utf-8")).hexdigest()[:length]


_PKG = Path(__file__).resolve().parent
# 결과에 영향을 주지 않는 진행 관리 모듈은 코드 지문에서 뺀다.
_NON_RESULT_MODULES = {"plan.py", "verify.py"}


def code_fingerprint(scope: str = "index") -> str:
    """결과를 바꾸는 코드의 지문. 설정이 같아도 코드가 바뀌면 해시가 바뀌게 한다(검증 V3에서 발견:
    파서 코드를 고쳐도 index_hash가 그대로여서 다른 결과가 같은 ID를 가졌다).
    - index: 인덱스 내용을 정하는 코드(parsers/, chunk*.py, pii.py)
    - run: 결과에 영향을 주는 ragkit 전체(진행 관리 모듈 제외)"""
    if scope == "index":
        files = sorted(_PKG.glob("parsers/*.py")) + sorted(_PKG.glob("chunk*.py")) + [_PKG / "pii.py"]
    else:
        files = sorted(f for f in _PKG.rglob("*.py") if f.name not in _NON_RESULT_MODULES)
    h = hashlib.sha256()
    for f in files:
        h.update(f.relative_to(_PKG).as_posix().encode())
        h.update(f.read_bytes())
    return h.hexdigest()[:12]


def corpus_doc_ids(cfg: dict, root: Path = ROOT) -> list[str]:
    """설정의 corpus.docs(문서 목록 파일)에 적힌 doc_id. '#' 줄과 빈 줄은 무시, 순서는 정렬로 고정."""
    path = root / cfg["corpus"]["docs"]
    ids = [l.strip() for l in path.read_text(encoding="utf-8").splitlines() if l.strip() and not l.lstrip().startswith("#")]
    if len(ids) != len(set(ids)):
        raise ValueError(f"코퍼스 목록에 중복 doc_id: {path}")
    return sorted(ids)


def index_hash(cfg: dict, root: Path = ROOT) -> str:
    """파서·청킹·임베딩 설정 + 코퍼스 문서 목록(내용) + 인덱스 코드 지문으로 만든 인덱스 버전 해시.
    코퍼스는 파일 경로가 아니라 목록 내용으로 해시한다: 같은 문서 묶음이면 같은 해시(R-063)."""
    missing = [s for s in INDEX_SECTIONS if s not in cfg]
    if missing:
        raise KeyError(f"index_hash에 필요한 섹션이 없음: {missing}")
    sec = {s: cfg[s] for s in INDEX_SECTIONS if s != "corpus"}
    return _sha({**sec, "_corpus": corpus_doc_ids(cfg, root), "_code": code_fingerprint("index")})


def run_hash(cfg: dict) -> str:
    """실험 전체 설정 + 결과 코드 지문 해시. 이름·메모 같은 설명용 키는 제외한다."""
    payload = {k: v for k, v in cfg.items() if k not in ("name", "notes")}
    payload["_code"] = code_fingerprint("run")
    return _sha(payload)


def check_pinned_models(cfg: dict) -> list[str]:
    """재현성 점검: 로컬 생성 모델이 태그가 아니라 digest로 고정됐는지 확인한다.

    문제가 없으면 빈 리스트, 있으면 경고 메시지 리스트를 반환한다.
    """
    warnings: list[str] = []
    gen = cfg.get("generation", {})
    if gen.get("provider") == "ollama":
        if not gen.get("digest"):
            warnings.append("generation.digest가 비어 있음: Ollama 태그는 갱신될 수 있으니 digest로 고정할 것")
        opts = gen.get("options", {})
        if opts.get("num_ctx", 0) < 8192:
            warnings.append("generation.options.num_ctx < 8192: 컨텍스트가 조용히 잘릴 수 있음")
        if opts.get("temperature", 1) != 0:
            warnings.append("generation.options.temperature != 0")
        if gen.get("think", True):
            warnings.append("generation.think가 꺼져 있지 않음")
    judge = cfg.get("judge", {})
    if judge and gen and judge.get("family") == gen.get("family"):
        warnings.append("채점 모델과 생성 모델이 같은 계열: 자기 채점 편향 위험")
    return warnings
