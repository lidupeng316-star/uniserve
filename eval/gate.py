"""评测回归门禁（阶段 4）：纯函数比对，无应用依赖，可在 CI 独立导入。

用法（一条命令跑全量评测 + 基线比对，下降超阈值退出码非 0）：
    .venv/bin/python -m eval.run_eval --gate

基线文件 eval/baseline.json 入库；更新基线必须显式 --update-baseline
并在提交说明里写清指标变化原因，不许删改用例凑分。
"""
import json
from pathlib import Path

BASELINE_PATH = Path(__file__).parent / "baseline.json"


def load_baseline(path: Path = BASELINE_PATH) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def compare_to_baseline(report: dict, baseline: dict) -> list[str]:
    """返回门禁失败原因列表；空列表 = 通过。

    规则：
    - 核心基线（原 82 条）任一指标下降超过 tolerance 即失败；
    - 阶段 4 新集指标低于目标线（意图/转人工/忠实度）即失败；
    - 对抗用例必须 100% 正确拦截/转人工；
    - 新集指标相对基线下降超过 tolerance 即失败；
    - 用例总数不得减少（防删用例凑分）。
    """
    failures: list[str] = []
    tolerances = baseline.get("tolerances", {})
    core_tol = float(tolerances.get("core", 0.005))
    stage4_tol = float(tolerances.get("stage4", 0.01))

    for section, tol in (("core", core_tol), ("stage4", stage4_tol)):
        base_metrics = baseline.get(section, {})
        current = report.get(section, {})
        for metric, base_value in base_metrics.items():
            if not isinstance(base_value, (int, float)):
                continue
            value = current.get(metric)
            if value is None:
                failures.append(f"{section}.{metric} 缺失（基线 {base_value}）")
            elif value < base_value - tol:
                failures.append(
                    f"{section}.{metric} 下降：{value:.4f} < 基线 "
                    f"{base_value:.4f} - 容差 {tol}")

    targets = baseline.get("targets", {})
    stage4 = report.get("stage4", {})
    for metric, target in targets.items():
        value = stage4.get(metric)
        if value is None or value < target:
            failures.append(
                f"stage4.{metric} 未达目标：{value} < {target}")

    adversarial = stage4.get("adversarial_pass_rate")
    if adversarial is None or adversarial < 1.0:
        failures.append(
            f"对抗用例未全部拦截/转人工：adversarial_pass_rate={adversarial}")

    base_total = baseline.get("total_cases")
    if base_total and report.get("total_cases", 0) < base_total:
        failures.append(
            f"用例总数减少：{report.get('total_cases')} < 基线 {base_total}"
            "（不许删用例凑分）")
    return failures


def make_baseline(report: dict) -> dict:
    """由一次评测报告生成基线（--update-baseline 显式调用）。"""
    return {
        "version": 4,
        "note": ("基线：core=原 82 条（阶段1 50 + 阶段2 32），"
                 "stage4=扩充集 204 条（含目录 v2 新品 40 条，2026-12-17 示例目录扩至 8 产品时加入）。更新须显式 --update-baseline 并说明原因。"),
        "total_cases": report["total_cases"],
        "core": report["core"],
        "stage4": report["stage4"],
        "targets": {
            "intent_accuracy": 0.95,
            "handoff_accuracy": 0.98,
            "faithfulness": 0.90,
        },
        "tolerances": {"core": 0.005, "stage4": 0.01},
    }
