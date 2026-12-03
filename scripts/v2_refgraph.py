"""P5 참조 그래프: v2 코퍼스 문서마다 '다른 내부 규정 이름 참조'와 이름 없는 위임을 뽑고,
이름 참조는 같은 기관의 코퍼스 문서 제목과 맞춰 본다(규칙 기반 추정. 게이트 값은 사람 확인 표본으로 잰다).

    python scripts/v2_refgraph.py --config configs/exp_v2_e4.yaml --out data/v2/refgraph.json \
        --sample plan/evidence/P5_ref_sample.json --n 100 --seed 20261128
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

import v2_org_select as S  # noqa: E402
from ragkit.config import index_hash, load_config  # noqa: E402
from ragkit.indexer import corpus_rows  # noqa: E402

# 이름 없는 위임: '별도로 정하는', '따로 정하는', '사장(원장·이사장)이 정하는' 등
UNNAMED = re.compile(r"(별도로|따로)\s*정하는|(사장|원장|이사장|회장|총장|위원장|센터장|본부장)이\s*(따로\s*)?정하는|별도의\s*(규정|지침|기준)")


def rnorm(title: str, org: str = "") -> str:
    """S.norm과 같되, '인사규정 세칙'·'보수규정 시행규칙'처럼 규정 이름 뒤에 붙은 세칙·시행규칙은 별개 문서로 둔다
    (S.norm은 끝말을 '규정'으로 바꿔 '인사규정규정'이 됨. 기관 선정 결과 재현을 위해 S.norm은 그대로 둔다)."""
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", title)
    t = re.sub(r"[\s·ㆍ・「」『』\"“”]", "", t)
    if org:
        t = t.replace(re.sub(r"\s", "", org), "")
    t = re.sub(r"^(임직원|직원)", "", t)
    if re.search(r"(규정|규칙)(시행)?(세칙|규칙|지침)$|시행(세칙|규칙)$", t):
        return t
    return re.sub(r"(규정|규칙|지침|세칙)$", "규정", t)


def doc_texts(chunks_path: Path) -> dict[str, str]:
    parts = defaultdict(list)
    for line in chunks_path.open(encoding="utf-8"):
        c = json.loads(line)
        parts[c["doc_id"]].append((c["ord"], re.sub(r"^\[[^\]]*\]\n", "", c["text"])))
    return {d: "\n".join(t for _, t in sorted(p)) for d, p in parts.items()}


def ref_mentions(text: str, own_title: str, org: str) -> list[dict]:
    """extract_refs와 같은 규칙으로 뽑되, 위치(문맥)를 함께 돌려준다. 같은 이름은 첫 위치 하나."""
    seen, out = set(), []
    for rx in (S.QUOTED, S.BARE):
        for m in rx.finditer(text):
            names = S.extract_refs(m.group(0) if rx is S.QUOTED else m.group(1) + "에", own_title, org)
            for n in ({rnorm(m.group(1), org)} if names else set()):
                if n in seen:
                    continue
                seen.add(n)
                a, b = max(0, m.start() - 70), min(len(text), m.end() + 50)
                out.append({"name": n, "surface": m.group(1), "context": text[a:b].replace("\n", " ")})
    return out


# I-073: 원문 발췌가 든 필드. 커밋본에서는 빼고, 전체본은 커밋 금지 경로에만 쓴다.
SOURCE_FIELDS = {"context", "unnamed_examples"}


def strip_source(obj):
    """원문 발췌 필드를 뺀 사본(커밋용)."""
    if isinstance(obj, dict):
        return {k: strip_source(v) for k, v in obj.items() if k not in SOURCE_FIELDS}
    if isinstance(obj, list):
        return [strip_source(v) for v in obj]
    return obj


def _write_pair(obj, public_path: Path, full_dir: Path) -> None:
    dump = lambda o: json.dumps(o, ensure_ascii=False, indent=1) + "\n"
    full_dir.mkdir(parents=True, exist_ok=True)
    (full_dir / public_path.name).write_text(dump(obj), encoding="utf-8")
    public_path.parent.mkdir(parents=True, exist_ok=True)
    public_path.write_text(dump(strip_source(obj)), encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--sample", required=True)
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--seed", type=int, default=20261128)
    ap.add_argument("--full-dir", default="data/v2/work",
                    help="원문 발췌(context 등)를 포함한 전체본 위치 — 커밋 금지 경로(I-073)")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    h = index_hash(cfg)
    rows = corpus_rows(cfg)
    texts = doc_texts(ROOT / "data" / "index" / h / "chunks.jsonl")
    by_org = defaultdict(list)
    for r in rows:
        by_org[r["org"]].append(r)
    titles = {org: {rnorm(r["title"], org): r["doc_id"] for r in rs} for org, rs in by_org.items()}

    docs, mentions = [], []
    for r in rows:
        t = texts.get(r["doc_id"], "")
        ms = ref_mentions(t, r["title"], r["org"]) if t else []
        for m in ms:
            m.update({"org": r["org"], "src_doc": r["doc_id"], "src_title": r["title"],
                      "auto_target": titles[r["org"]].get(m["name"])})
            mentions.append(m)
        un = [t[max(0, x.start() - 60):x.end() + 40].replace("\n", " ") for x in UNNAMED.finditer(t)]
        docs.append({"doc_id": r["doc_id"], "org": r["org"], "title": r["title"], "parsed": bool(t),
                     "named_refs": len(ms), "unnamed": len(un), "unnamed_examples": un[:3]})
    resolved = sum(1 for m in mentions if m["auto_target"])
    summary = {"index_hash": h, "docs": len(docs), "orgs": len(by_org), "named_mentions": len(mentions),
               "named_resolved_auto": resolved, "unnamed_total": sum(d["unnamed"] for d in docs),
               "note": "auto_target은 이름 정규화가 같은 코퍼스 문서. 정밀도·충족률은 사람 확인 표본으로 잰다."}
    graph = {"summary": summary, "docs": docs, "mentions": mentions}
    _write_pair(graph, Path(a.out), Path(a.full_dir))

    # 사람 확인 표본: 시드 고정 무작위 n건(전체가 n건 미만이면 전수). 자동 매칭 결과는 확인 화면에 보이지 않는다.
    rng = random.Random(a.seed)
    pick = mentions if len(mentions) <= a.n else rng.sample(mentions, a.n)
    sample = [{"id": f"S{i:03d}", **{k: m[k] for k in ("org", "src_doc", "src_title", "surface", "name", "context")},
               "candidates": sorted({r["title"] for r in by_org[m["org"]]})} for i, m in enumerate(pick, 1)]
    _write_pair({"seed": a.seed, "population": len(mentions), "n": len(sample), "items": sample},
                Path(a.sample), Path(a.full_dir))
    print(json.dumps(summary, ensure_ascii=False), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
