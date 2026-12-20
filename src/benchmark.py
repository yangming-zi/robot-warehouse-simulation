# -*- coding: utf-8 -*-
"""
多种子评估基线(不修改任何原有文件,只复用 main.py 里的场景构造函数)。

为什么需要它:设计文档第 12~15 节多次记录"单次仿真/换一个种子结论就翻转"
(例如货梯 1/2/3 台的对比在三次改动里排序都不一样)。以后任何调参或策略改动,
都应该用同一批种子跑一遍、看均值和置信区间,而不是看单次结果。

用法(在 src 目录下):
    python benchmark.py run                       # 两个场景 × 40 个种子,标签 baseline(约几秒)
    python benchmark.py run --opp 60 --label opp60   # 启用机会充电(charging.py)
    python benchmark.py run --scenario main --seeds 20 --label v2
    python benchmark.py compare ../output/benchmark_main_baseline.json ../output/benchmark_main_v2.json

输出(output/ 目录):
    benchmark_<scenario>_<label>.json   每个种子的原始指标 + 汇总
    benchmark_<label>.md                可读的 KPI 汇总表

关键约定:
  - 种子通过 sim.rng.seed(seed) 在场景构造完成后重置(任务生成器与 CSV 订单构造器共用该 rng),
    所以种子 7(标准场景)和 16(抛锚场景)能精确复现 summary.json / summary_stranded_demo.json。
  - 对比两次实验时按"同种子配对"计算差值,比直接比较均值更不容易被噪声误导。
"""
import os
import sys
import json
import math
import time
import argparse

os.environ.setdefault("MPLBACKEND", "Agg")      # 不需要画图,避免无界面环境报错
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
OUTPUT_DIR = os.path.join(HERE, "..", "output")
DATA_DIR = os.path.join(HERE, "..", "data")

import main as M                      # noqa: E402  (复用场景构造:参数只在 main.py 一处维护)
from robot import RobotState          # noqa: E402

# 指标: key -> (中文名, 方向)  方向: +1 越大越好, -1 越小越好, 0 仅供参考
METRICS = {
    "tasks_completed":        ("完成任务数", +1),
    "throughput_per_100":     ("吞吐(任务/100步)", +1),
    "pending_at_end":         ("期末积压", -1),
    "avg_task_duration":      ("平均任务耗时(步)", -1),
    "mean_utilization":       ("平均机器人利用率", 0),
    "max_walk_blocked":       ("行走中连续不动最长(步)", -1),
    "min_battery":            ("全程最低电量(%)", +1),
    "low_battery_at_end":     ("期末电量<10%的台数", -1),
    "charge_burst_25":        ("25步窗口内最多同时去充电次数", -1),
    "total_charge_trips":     ("充电出行次数", 0),
    "stranded_events":        ("抛锚次数", -1),
    "tasks_failed_after_strand": ("抛锚致失败任务数", -1),
    "collision_replans":      ("碰撞绕行次数", 0),
}

# 95% 双侧 t 临界值(自由度 -> 值),种子数少时比 1.96 更诚实
_T975 = {1: 12.71, 2: 4.30, 3: 3.18, 4: 2.78, 5: 2.57, 6: 2.45, 7: 2.36, 8: 2.31,
         9: 2.26, 10: 2.23, 11: 2.20, 12: 2.18, 13: 2.16, 14: 2.14, 15: 2.13,
         16: 2.12, 17: 2.11, 18: 2.10, 19: 2.09, 20: 2.09, 25: 2.06, 30: 2.04}


def t_crit(df):
    if df <= 0:
        return float("nan")
    for k in sorted(_T975):
        if df <= k:
            return _T975[k]
    return 1.96


def mean_std_ci(values):
    n = len(values)
    m = sum(values) / n
    if n < 2:
        return m, 0.0, 0.0
    var = sum((v - m) ** 2 for v in values) / (n - 1)
    sd = math.sqrt(var)
    return m, sd, t_crit(n - 1) * sd / math.sqrt(n)


def build_sim(scenario, seed, opp=None):
    """opp: None=原策略;数字=启用机会充电(charging.py),该数字为机会充电电量阈值(%)。"""
    if scenario == "main":
        sim, _ = M.make_main_sim(DATA_DIR)
        n_ticks = M.MAIN_TICKS
    elif scenario == "stranded":
        sim, _ = M.make_stranded_sim()
        n_ticks = M.STRANDED_TICKS
    else:
        raise ValueError(scenario)
    sim.rng.seed(seed)
    if opp is not None:
        from charging import install_opportunistic
        install_opportunistic(sim, opp_threshold=float(opp), reserve_slots=1)
    return sim, n_ticks


def collect_metrics(sim):
    s = sim.summary()
    ticks = s["total_ticks"] or 1

    # 行走中连续不动最长(步):状态是"行走中"但格子没变 = 被挡/拥堵
    last, streak, max_streak = {}, {}, 0
    min_bat = 100.0
    for snap in sim.history:
        for (rid, fid, pos, state, _carry, _reloc, _ctrip, bat) in snap["robots"]:
            if state == RobotState.WALKING.value and last.get(rid) == (fid, pos):
                streak[rid] = streak.get(rid, 0) + 1
                max_streak = max(max_streak, streak[rid])
            else:
                streak[rid] = 0
            last[rid] = (fid, pos)
            min_bat = min(min_bat, bat)

    # 充电扎堆程度:任意 25 步窗口内发生的充电出行次数最大值
    trip_ticks = sorted(t for (t, _rid, _fid) in sim.battery_manager.charge_trips)
    burst, j = 0, 0
    for i, t in enumerate(trip_ticks):
        while trip_ticks[j] < t - 24:
            j += 1
        burst = max(burst, i - j + 1)

    util = list(s["robot_utilization"].values())
    return {
        "tasks_completed": s["tasks_completed"],
        "throughput_per_100": round(s["tasks_completed"] * 100.0 / ticks, 3),
        "pending_at_end": s["pending_at_end"],
        "avg_task_duration": s["avg_task_duration_ticks"],
        "mean_utilization": round(sum(util) / len(util), 4) if util else 0.0,
        "max_walk_blocked": max_streak,
        "min_battery": min_bat,
        "low_battery_at_end": sum(1 for v in s["battery_final_pct"].values() if v < 10),
        "charge_burst_25": burst,
        "total_charge_trips": s["total_charge_trips"],
        "stranded_events": s["stranded_events"],
        "tasks_failed_after_strand": s["tasks_failed_after_strand"],
        "collision_replans": s["collision_replans"],
    }


def run_scenario(scenario, seeds, label, opp=None):
    runs = {}
    t0 = time.time()
    n_ticks = None
    for sd in seeds:
        sim, n_ticks = build_sim(scenario, sd, opp=opp)
        sim.run(n_ticks=n_ticks)
        runs[str(sd)] = collect_metrics(sim)
    agg = {}
    for key in METRICS:
        vals = [runs[str(sd)][key] for sd in seeds]
        m, sd_, ci = mean_std_ci(vals)
        agg[key] = {"mean": round(m, 3), "std": round(sd_, 3), "ci95": round(ci, 3),
                    "min": min(vals), "max": max(vals)}
    result = {"label": label, "scenario": scenario, "ticks": n_ticks,
              "seeds": list(seeds), "runs": runs, "agg": agg,
              "elapsed_sec": round(time.time() - t0, 1)}
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    path = os.path.join(OUTPUT_DIR, f"benchmark_{scenario}_{label}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return result, path


SCENARIO_TITLE = {"main": "标准场景(8 台,默认耗电,叠加 CSV 订单)",
                  "stranded": "高耗电场景(11 台,每格耗电 0.9)"}


def markdown_table(result):
    n = len(result["seeds"])
    lines = [f"### {SCENARIO_TITLE.get(result['scenario'], result['scenario'])}",
             f"{n} 个种子 × {result['ticks']} 步;表中为 均值 ± 95% 置信半宽,括号内为 [最小, 最大]。", "",
             "| 指标 | 均值 ± 95%CI | [最小, 最大] | 方向 |", "|---|---|---|---|"]
    arrow = {+1: "越大越好", -1: "越小越好", 0: "参考"}
    for key, (name, d) in METRICS.items():
        a = result["agg"][key]
        lines.append(f"| {name} | {a['mean']} ± {a['ci95']} | [{a['min']}, {a['max']}] | {arrow[d]} |")
    return "\n".join(lines)


def cmd_run(args):
    scenarios = ["main", "stranded"] if args.scenario == "all" else [args.scenario]
    seeds = list(range(1, args.seeds + 1))
    md = [f"# 多种子评估基线 — {args.label}", ""]
    for sc in scenarios:
        res, path = run_scenario(sc, seeds, args.label, opp=args.opp)
        print(f"[{sc}] 完成,用时 {res['elapsed_sec']}s -> {os.path.normpath(path)}")
        md.append(markdown_table(res))
        md.append("")
    md_path = os.path.join(OUTPUT_DIR, f"benchmark_{args.label}.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md))
    print("\n".join(md))
    print(f"\n汇总表已写入 {os.path.normpath(md_path)}")


def cmd_compare(args):
    a = json.load(open(args.a, encoding="utf-8"))
    b = json.load(open(args.b, encoding="utf-8"))
    if a["scenario"] != b["scenario"]:
        print("两份结果不是同一个场景,无法配对比较。")
        return
    common = [s for s in a["runs"] if s in b["runs"]]
    print(f"场景 {a['scenario']}:{a['label']} → {b['label']},共同种子 {len(common)} 个(配对差值 = B - A)")
    print(f"{'指标':<30}{'A均值':>10}{'B均值':>10}{'差值±95%CI':>20}  结论")
    for key, (name, d) in METRICS.items():
        diffs = [b["runs"][s][key] - a["runs"][s][key] for s in common]
        m, _sd, ci = mean_std_ci(diffs)
        ma = sum(a["runs"][s][key] for s in common) / len(common)
        mb = sum(b["runs"][s][key] for s in common) / len(common)
        if abs(m) <= ci:
            verdict = "无显著差异(在噪声内)"
        elif d == 0:
            verdict = "有显著变化"
        else:
            verdict = "显著改善" if m * d > 0 else "显著变差"
        print(f"{name:<24}{ma:>10.2f}{mb:>10.2f}{m:>+12.2f} ±{ci:<7.2f}  {verdict}")


def main():
    ap = argparse.ArgumentParser(description="多种子评估基线")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run")
    r.add_argument("--scenario", choices=["main", "stranded", "all"], default="all")
    r.add_argument("--seeds", type=int, default=40)
    r.add_argument("--label", default="baseline")
    r.add_argument("--opp", type=float, default=None, help="启用机会充电,值为电量阈值(%%),例如 60")
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    args = ap.parse_args()
    if args.cmd == "run":
        cmd_run(args)
    elif args.cmd == "compare":
        cmd_compare(args)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
