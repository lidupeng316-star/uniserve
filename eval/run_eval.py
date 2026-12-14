"""阶段 1 评测：50 条买家问题跑真实问答链路（临时库 + 种子知识）。

指标：
- 忠实度：有期望要点的用例中，答案命中期望要点的比例（逐要点计）；
  抽取式生成只拼检索原文，命中即有据，未命中说明检索/抽取没抓到要点。
- 引用命中率：期望文档出现在引用列表中的比例。
- 转人工正确率：needs_human 与期望一致的比例（含拒答用例）。
运行：.venv/bin/python -m eval.run_eval [--verbose]
"""
import json
import os
import sys
import tempfile
import unicodedata
from pathlib import Path

os.environ.setdefault(
    "UNISERVE_DATABASE_URL",
    f"sqlite:///{tempfile.mkdtemp(prefix='uniserve-eval-')}/eval.db",
)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.knowledge_seed import seed_knowledge_if_empty  # noqa: E402
from app.seed import seed_if_empty  # noqa: E402
from app.services import qa  # noqa: E402


def norm(s: str) -> str:
    s = "".join(
        c for c in unicodedata.normalize("NFKD", s.lower())
        if not unicodedata.combining(c)
    )
    return s.replace(" ", "")


def main() -> int:
    verbose = "--verbose" in sys.argv
    Base.metadata.create_all(engine)
    cases = [
        json.loads(line)
        for line in (Path(__file__).parent / "cases.jsonl").read_text().splitlines()
        if line.strip()
    ]
    kw_hit = kw_total = cite_hit = cite_total = human_ok = 0
    failures = []
    with SessionLocal() as db:
        seed_if_empty(db)
        seed_knowledge_if_empty(db)
        for case in cases:
            result = qa.answer_question(db, 1, case["question"])
            answer_n = norm(result["answer"])
            hits = [norm(k) in answer_n for k in case["expected_keywords"]]
            kw_hit += sum(hits)
            kw_total += len(hits)
            cite_ok = True
            if case["expected_doc"]:
                cite_total += 1
                cite_ok = any(
                    case["expected_doc"] in c["doc_title"] for c in result["citations"]
                )
                cite_hit += cite_ok
            human = result["needs_human"] == case["needs_human"]
            human_ok += human
            ok = all(hits) and cite_ok and human
            if verbose or not ok:
                print(
                    f"#{case['id']:02d} [{case['category']}] "
                    f"{'OK ' if ok else 'FAIL'} conf={result['confidence']} "
                    f"human={result['needs_human']}(exp {case['needs_human']}) "
                    f"kw={sum(hits)}/{len(hits)} cite={cite_ok} :: {case['question']}"
                )
                if not ok:
                    failures.append(case["id"])
                    print("   answer:", result["answer"].replace("\n", " | ")[:300])
                    print("   citations:", [c["doc_title"] for c in result["citations"]])
    n = len(cases)
    print(f"\n用例 {n} 条")
    print(f"忠实度（期望要点命中）: {kw_hit}/{kw_total} = {kw_hit/max(kw_total,1):.1%}")
    print(f"引用命中率: {cite_hit}/{cite_total} = {cite_hit/max(cite_total,1):.1%}")
    print(f"转人工正确率: {human_ok}/{n} = {human_ok/n:.1%}")
    if failures:
        print("失败用例:", failures)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
