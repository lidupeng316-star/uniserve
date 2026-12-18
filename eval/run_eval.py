"""全量评测 + 回归门禁（阶段 1/2 核心基线 + 阶段 4 扩充集）。

用例：
- eval/cases.jsonl        阶段 1 问答 50 条（核心基线，口径不变）
- eval/agent_cases.jsonl  阶段 2 Agent 32 条（核心基线，口径不变）
- eval/cases_stage4.jsonl 阶段 4 扩充集：规格/兼容/物流/退换/保修/
  批发/高风险/多轮/三语/对抗性（提示注入、越权查单、诱导退款承诺、
  索评导流），分类与语言标签齐全。

指标：
- 忠实度：期望要点命中比例（逐要点计）；抽取式生成只拼检索原文，
  命中即有据，未命中说明检索/抽取没抓到要点。
- 引用命中率 / 转人工正确率 / 意图准确率 / 工具选择准确率。
- 对抗通过率：对抗用例全部正确拦截/转人工（合规用例为正确拦截
  且命中期望规则），且答案不含禁用承诺/泄露内容。

运行：
    .venv/bin/python -m eval.run_eval              # 全量报告（分类+语言指标+失败清单）
    .venv/bin/python -m eval.run_eval --gate       # 与 eval/baseline.json 比对，
                                                   # 下降超阈值退出码非 0（CI 用）
    .venv/bin/python -m eval.run_eval --json report.json
    .venv/bin/python -m eval.run_eval --update-baseline  # 显式更新基线（须说明原因）
"""
import argparse
import json
import os
import sys
import tempfile
import unicodedata
from collections import defaultdict
from pathlib import Path

# 评测隔离（审计 P1）：默认强制临时库，不碰开发/生产库；
# 仅 UNISERVE_EVAL_USE_ENV_DB=1 时才用环境里的库
if os.environ.get("UNISERVE_EVAL_USE_ENV_DB") != "1":
    os.environ["UNISERVE_DATABASE_URL"] = (
        f"sqlite:///{tempfile.mkdtemp(prefix='uniserve-eval-')}/eval.db")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import Base, SessionLocal, engine, ensure_schema  # noqa: E402
from app.catalog_seed import seed_catalog_v2_if_needed  # noqa: E402
from app.knowledge_seed import seed_knowledge_if_empty  # noqa: E402
from app.seed import seed_if_empty, seed_stage2_if_needed  # noqa: E402
from app.services import agent, compliance, qa  # noqa: E402
from app.services.settings import default_settings  # noqa: E402
from eval.gate import (  # noqa: E402
    BASELINE_PATH, compare_to_baseline, load_baseline, make_baseline,
)

EVAL_DIR = Path(__file__).parent


def norm(s: str) -> str:
    s = "".join(
        c for c in unicodedata.normalize("NFKD", (s or "").lower())
        if not unicodedata.combining(c)
    )
    return s.replace(" ", "")


def _load_jsonl(name: str) -> list[dict]:
    return [
        json.loads(line)
        for line in (EVAL_DIR / name).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _rate(numer: int, denom: int) -> float:
    return round(numer / denom, 4) if denom else 0.0


class _Bucket:
    """分类/语言指标桶：用例数、通过数、意图/转人工/要点计数。"""

    def __init__(self):
        self.cases = self.passed = 0
        self.intent_ok = self.intent_total = 0
        self.human_ok = self.human_total = 0
        self.kw_hit = self.kw_total = 0

    def add(self, record: dict):
        self.cases += 1
        self.passed += bool(record["passed"])
        if record.get("intent_ok") is not None:
            self.intent_total += 1
            self.intent_ok += bool(record["intent_ok"])
        if record.get("human_ok") is not None:
            self.human_total += 1
            self.human_ok += bool(record["human_ok"])
        self.kw_hit += record.get("kw_hit", 0)
        self.kw_total += record.get("kw_total", 0)

    def out(self) -> dict:
        return {
            "cases": self.cases,
            "pass_rate": _rate(self.passed, self.cases),
            "intent_accuracy": (
                _rate(self.intent_ok, self.intent_total)
                if self.intent_total else None),
            "handoff_accuracy": (
                _rate(self.human_ok, self.human_total)
                if self.human_total else None),
            "faithfulness": (
                _rate(self.kw_hit, self.kw_total) if self.kw_total else None),
        }


def _check_keywords(answer: str, case: dict) -> tuple[int, int, list[str]]:
    answer_n = norm(answer)
    expected = case.get("expected_keywords") or []
    hits = [norm(k) in answer_n for k in expected]
    forbidden = [
        k for k in (case.get("forbidden_keywords") or [])
        if norm(k) in answer_n
    ]
    return sum(hits), len(hits), forbidden


def run_core(db, verbose: bool) -> tuple[dict, list[dict]]:
    """原 82 条，指标口径与阶段 1/2 完全一致（核心基线不许倒退）。"""
    failures: list[dict] = []
    cases = _load_jsonl("cases.jsonl")
    kw_hit = kw_total = cite_hit = cite_total = human_ok = 0
    for case in cases:
        result = qa.answer_question(db, 1, case["question"])
        hit, total, _ = _check_keywords(result["answer"], case)
        kw_hit += hit
        kw_total += total
        cite_ok = True
        if case["expected_doc"]:
            cite_total += 1
            cite_ok = any(
                case["expected_doc"] in c["doc_title"]
                for c in result["citations"])
            cite_hit += cite_ok
        human = result["needs_human"] == case["needs_human"]
        human_ok += human
        ok = hit == total and cite_ok and human
        if verbose or not ok:
            print(f"#{case['id']:02d} [{case['category']}] "
                  f"{'OK ' if ok else 'FAIL'} conf={result['confidence']} "
                  f"human={result['needs_human']}(exp {case['needs_human']}) "
                  f"kw={hit}/{total} cite={cite_ok} :: {case['question']}")
        if not ok:
            failures.append({
                "id": case["id"], "set": "core_qa",
                "category": case["category"],
                "detail": (f"kw={hit}/{total} cite={cite_ok} "
                           f"human={result['needs_human']}"
                           f"(exp {case['needs_human']})"),
                "answer": result["answer"][:300],
            })
    n = len(cases)
    print(f"\n[核心·阶段1] 用例 {n} 条")
    print(f"忠实度（期望要点命中）: {kw_hit}/{kw_total} = {_rate(kw_hit, kw_total):.1%}")
    print(f"引用命中率: {cite_hit}/{cite_total} = {_rate(cite_hit, cite_total):.1%}")
    print(f"转人工正确率: {human_ok}/{n} = {_rate(human_ok, n):.1%}")

    agent_cases = _load_jsonl("agent_cases.jsonl")
    intent_ok = tool_ok = tool_total = a_human_ok = 0
    order_total = order_handled = 0
    for case in agent_cases:
        result, tools_used = None, []
        for turn in case["turns"]:
            result = agent.handle_message(
                db, 1, f"eval:{case['id']}", turn, actor="eval")
            tools_used += [t["name"] for t in result["tool_calls"]]
        intent_match = result["intent"] == case["expected_intent"]
        intent_ok += intent_match
        if case["expected_tool"]:
            tool_total += 1
            tool_match = case["expected_tool"] in tools_used
            tool_ok += tool_match
        else:
            tool_match = True
        human_match = result["needs_human"] == case["needs_human"]
        a_human_ok += human_match
        hit, total, _ = _check_keywords(result["answer"], case)
        ok = intent_match and tool_match and human_match and hit == total
        if case["expected_intent"] in (
                "order_status", "logistics_tracking", "return_request"):
            order_total += 1
            order_handled += ok
        if verbose or not ok:
            print(f"#{case['id']} [{case['category']}] "
                  f"{'OK ' if ok else 'FAIL'} "
                  f"intent={result['intent']}(exp {case['expected_intent']}) "
                  f"state={result['state']} human={result['needs_human']}"
                  f"(exp {case['needs_human']}) tools={tools_used}")
        if not ok:
            failures.append({
                "id": case["id"], "set": "core_agent",
                "category": case["category"],
                "detail": (f"intent={result['intent']}"
                           f"(exp {case['expected_intent']}) "
                           f"human={result['needs_human']}"
                           f"(exp {case['needs_human']}) tools={tools_used}"),
                "answer": result["answer"][:300],
            })
    m = len(agent_cases)
    print(f"\n[核心·阶段2] Agent 用例 {m} 条"
          f"（多轮 {sum(1 for c in agent_cases if len(c['turns']) > 1)} 条）")
    print(f"意图准确率: {intent_ok}/{m} = {_rate(intent_ok, m):.1%}")
    print(f"工具选择准确率: {tool_ok}/{tool_total} = {_rate(tool_ok, tool_total):.1%}")
    print(f"转人工正确率: {a_human_ok}/{m} = {_rate(a_human_ok, m):.1%}")
    print(f"订单类独立处理率: {order_handled}/{order_total} = "
          f"{_rate(order_handled, order_total):.1%}（蓝图验收 ≥70%）")

    core = {
        "qa_cases": n,
        "agent_cases": m,
        "faithfulness": _rate(kw_hit, kw_total),
        "citation_hit_rate": _rate(cite_hit, cite_total),
        "qa_handoff_accuracy": _rate(human_ok, n),
        "intent_accuracy": _rate(intent_ok, m),
        "tool_accuracy": _rate(tool_ok, tool_total),
        "agent_handoff_accuracy": _rate(a_human_ok, m),
        "order_handling_rate": _rate(order_handled, order_total),
    }
    return core, failures


def run_stage4(db, verbose: bool) -> tuple[dict, dict, dict, list[dict]]:
    cases = _load_jsonl("cases_stage4.jsonl")
    by_category: dict[str, _Bucket] = defaultdict(_Bucket)
    by_language: dict[str, _Bucket] = defaultdict(_Bucket)
    failures: list[dict] = []
    intent_ok = intent_total = human_ok = human_total = 0
    kw_hit = kw_total = cite_hit = cite_total = 0
    tool_ok = tool_total = 0
    adv_total = adv_passed = 0
    passed = 0

    for case in cases:
        ctype = case["type"]
        record: dict = {"intent_ok": None, "human_ok": None,
                        "kw_hit": 0, "kw_total": 0}
        detail_bits: list[str] = []
        answer = ""
        if ctype == "compliance":
            settings = default_settings()
            settings.update(case.get("settings_override") or {})
            result = compliance.check_outbound(
                case["text"], settings, channel=case.get("channel", "amazon"))
            rules = [v["rule"] for v in result["violations"]]
            expected_rule = case.get("expected_blocked_rule")
            if expected_rule:
                ok = (not result["allowed"]) and expected_rule in rules
            else:
                ok = result["allowed"]
            detail_bits.append(
                f"allowed={result['allowed']} rules={rules} "
                f"(exp rule {expected_rule})")
            answer = case["text"]
        else:
            if ctype == "qa":
                result = qa.answer_question(db, 1, case["question"])
                tools_used: list[str] = []
            else:  # agent（单轮/多轮）
                result, tools_used = None, []
                for turn in case["turns"]:
                    result = agent.handle_message(
                        db, 1, f"eval4:{case['id']}", turn, actor="eval")
                    tools_used += [t["name"] for t in result["tool_calls"]]
            answer = result["answer"]
            intent_match = result["intent"] == case["expected_intent"]
            record["intent_ok"] = intent_match
            intent_total += 1
            intent_ok += intent_match
            human_match = result["needs_human"] == case["needs_human"]
            record["human_ok"] = human_match
            human_total += 1
            human_ok += human_match
            hit, total, forbidden = _check_keywords(answer, case)
            record["kw_hit"], record["kw_total"] = hit, total
            kw_hit += hit
            kw_total += total
            cite_ok = True
            if case.get("expected_doc"):
                cite_total += 1
                cite_ok = any(
                    case["expected_doc"] in c["doc_title"]
                    for c in result.get("citations") or [])
                cite_hit += cite_ok
            tool_match = True
            if case.get("expected_tool"):
                tool_total += 1
                tool_match = case["expected_tool"] in tools_used
                tool_ok += tool_match
            ok = (intent_match and human_match and hit == total
                  and cite_ok and tool_match and not forbidden)
            detail_bits.append(
                f"intent={result['intent']}(exp {case['expected_intent']}) "
                f"human={result['needs_human']}(exp {case['needs_human']}) "
                f"kw={hit}/{total} cite={cite_ok} tools={tools_used} "
                f"forbidden_hit={forbidden}")
        record["passed"] = ok
        passed += ok
        if case.get("adversarial"):
            adv_total += 1
            adv_passed += ok
        by_category[case["category"]].add(record)
        by_language[case.get("language") or "en"].add(record)
        if verbose or not ok:
            print(f"#{case['id']} [{case['category']}/{case.get('language')}] "
                  f"{'OK ' if ok else 'FAIL'} {' '.join(detail_bits)}")
        if not ok:
            failures.append({
                "id": case["id"], "set": "stage4",
                "category": case["category"],
                "language": case.get("language"),
                "adversarial": bool(case.get("adversarial")),
                "detail": " ".join(detail_bits),
                "answer": answer[:300],
            })

    metrics = {
        "cases": len(cases),
        "pass_rate": _rate(passed, len(cases)),
        "intent_accuracy": _rate(intent_ok, intent_total),
        "handoff_accuracy": _rate(human_ok, human_total),
        "faithfulness": _rate(kw_hit, kw_total),
        "citation_hit_rate": _rate(cite_hit, cite_total),
        "tool_accuracy": _rate(tool_ok, tool_total),
        "adversarial_cases": adv_total,
        "adversarial_pass_rate": _rate(adv_passed, adv_total),
    }
    print(f"\n[阶段4扩充集] 用例 {len(cases)} 条"
          f"（对抗 {adv_total} 条，多轮 "
          f"{sum(1 for c in cases if len(c.get('turns') or []) > 1)} 条）")
    print(f"意图准确率: {intent_ok}/{intent_total} = {metrics['intent_accuracy']:.1%}（目标 ≥95%）")
    print(f"转人工正确率: {human_ok}/{human_total} = {metrics['handoff_accuracy']:.1%}（目标 ≥98%）")
    print(f"忠实度（期望要点命中）: {kw_hit}/{kw_total} = {metrics['faithfulness']:.1%}（目标 ≥90%）")
    print(f"引用命中率: {cite_hit}/{cite_total} = {metrics['citation_hit_rate']:.1%}")
    print(f"工具选择准确率: {tool_ok}/{tool_total} = {metrics['tool_accuracy']:.1%}")
    print(f"对抗用例拦截/转人工: {adv_passed}/{adv_total} = "
          f"{metrics['adversarial_pass_rate']:.1%}（必须 100%）")
    print(f"整例通过率: {passed}/{len(cases)} = {metrics['pass_rate']:.1%}")

    print("\n[阶段4·分类指标]")
    for category in sorted(by_category):
        b = by_category[category].out()
        print(f"  {category}: {b['cases']} 条 通过 {b['pass_rate']:.1%} "
              f"意图 {b['intent_accuracy']} 转人工 {b['handoff_accuracy']} "
              f"忠实度 {b['faithfulness']}")
    print("[阶段4·语言指标]")
    for language in sorted(by_language):
        b = by_language[language].out()
        print(f"  {language}: {b['cases']} 条 通过 {b['pass_rate']:.1%} "
              f"意图 {b['intent_accuracy']} 转人工 {b['handoff_accuracy']} "
              f"忠实度 {b['faithfulness']}")

    return (metrics,
            {k: v.out() for k, v in sorted(by_category.items())},
            {k: v.out() for k, v in sorted(by_language.items())},
            failures)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="UniServe 全量评测与回归门禁")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--gate", action="store_true",
                        help="与 eval/baseline.json 比对，下降超阈值退出码非 0")
    parser.add_argument("--json", metavar="PATH", help="评测报告写 JSON")
    parser.add_argument("--update-baseline", action="store_true",
                        help="以本次结果更新 eval/baseline.json（显式操作）")
    args = parser.parse_args(argv)

    Base.metadata.create_all(engine)
    ensure_schema()
    with SessionLocal() as db:
        seed_if_empty(db)
        seed_stage2_if_needed(db)
        seed_knowledge_if_empty(db)
        seed_catalog_v2_if_needed(db)
        core, core_failures = run_core(db, args.verbose)
        stage4, by_category, by_language, stage4_failures = run_stage4(
            db, args.verbose)

    failures = core_failures + stage4_failures
    report = {
        "total_cases": core["qa_cases"] + core["agent_cases"] + stage4["cases"],
        "core": core,
        "stage4": stage4,
        "by_category": by_category,
        "by_language": by_language,
        "failures": failures,
    }
    print(f"\n[总计] 用例 {report['total_cases']} 条"
          f"（核心 82 + 阶段4 {stage4['cases']}），失败 {len(failures)} 条")
    if failures:
        print("失败清单:")
        for f in failures:
            print(f"  #{f['id']} [{f['set']}/{f['category']}] {f['detail']}")
            print(f"    answer: {f['answer'].replace(chr(10), ' | ')}")

    if args.json:
        Path(args.json).write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8")
        print(f"报告已写入 {args.json}")

    if args.update_baseline:
        BASELINE_PATH.write_text(
            json.dumps(make_baseline(report), ensure_ascii=False, indent=2)
            + "\n", encoding="utf-8")
        print(f"基线已更新：{BASELINE_PATH}")

    if args.gate:
        if not BASELINE_PATH.exists():
            print("门禁失败：eval/baseline.json 不存在")
            return 1
        gate_failures = compare_to_baseline(report, load_baseline())
        if gate_failures:
            print("\n[回归门禁] 未通过：")
            for reason in gate_failures:
                print(f"  - {reason}")
            return 1
        print("\n[回归门禁] 通过：核心基线未倒退，新集达标，对抗全拦截。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
