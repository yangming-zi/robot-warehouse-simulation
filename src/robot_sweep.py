# -*- coding: utf-8 -*-
"""
机器人编制 × 任务到达率 扫描(不修改任何现有文件,只复用 warehouse/simulation 的构造件)。

目的:标准场景(8 台)400 步只完成约 43.6 个任务、期末积压 22.4(见 output/benchmark_baseline.md),
设计文档认为瓶颈是机器人总数而非货梯数量(docs 第 12 节)。本脚本回答两个问题:
  1. 固定到达率,机器人从几台加到几台,吞吐还在明显增长?从哪里开始收益递减?
  2. 固定机器人数(当前 8 台),需求涨到多少倍,积压会失控?

做法:新写一个场景构造函数 build_scaled_sim(total_robots, rate_mult, seed),按
make_main_sim 里的楼层占比(1:2:3 层机器人数之比 2:3:3)和到达率(1/2/3 层的 inbound/
outbound 基准 + transfer/transfer_back)等比缩放,不叠加 sample_orders.csv(那 20 条是
固定的,会在低机器人数/低到达率时占比过大,干扰"按比例缩放"这个干净的对照)。

用法(在 src 目录下):
    python robot_sweep.py counts                 # 固定到达率=1x,扫机器人数,找拐点
    python robot_sweep.py demand                 # 固定机器人数=8,扫到达率倍数,找失控点
    python robot_sweep.py grid                   # 两个维度都扫(更慢),给出配置建议表

输出:output/robot_sweep_<which>.json / .md
"""
import os
import sys
import json
import math
import time

os.environ.setdefault("MPLBACKEND", "Agg")
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
OUTPUT_DIR = os.path.join(HERE, "..", "output")

from warehouse import build_default_floor      # noqa: E402
from lift import Lift, LiftGroup               # noqa: E402
from simulation import Building, WarehouseBuildingSimulation   # noqa: E402

# 与 main.py 的 make_main_sim 保持一致的基准配置,方便和 benchmark_baseline 对照
BASE_FLOOR_RATIO = {1: 2, 2: 3, 3: 3}            # 8 台时各层台数,用作缩放比例
BASE_INBOUND = {1: 0.02, 2: 0.015, 3: 0.01}
BASE_OUTBOUND = {1: 0.005, 2: 0.02, 3: 0.05}
BASE_TRANSFER = 0.02
BASE_TRANSFER_BACK = 0.005
TICKS = 400


def _scale_floor_counts(total_robots):
    """按 2:3:3 比例把 total_robots 分到三层,每层至少 1 台,余数给占比最大的层。"""
    ratio_sum = sum(BASE_FLOOR_RATIO.values())
    raw = {fid: total_robots * r / ratio_sum for fid, r in BASE_FLOOR_RATIO.items()}
    counts = {fid: max(1, int(v)) for fid, v in raw.items()}
    remainder = total_robots - sum(counts.values())
    # 按小数部分从大到小把余数(可能为负)分配/扣减
    order = sorted(raw, key=lambda fid: raw[fid] - int(raw[fid]), reverse=True)
    i = 0
    while remainder != 0:
        fid = order[i % len(order)]
        if remainder > 0:
            counts[fid] += 1
            remainder -= 1
        elif counts[fid] > 1:
            counts[fid] -= 1
            remainder += 1
        i += 1
    return counts


def build_scaled_sim(total_robots, rate_mult, seed):
    floor_ids = (1, 2, 3)
    floors = {fid: build_default_floor(f"floor{fid}", kind=str(fid)) for fid in floor_ids}
    lifts = [Lift(lift_id=name, floor_ids=list(floor_ids), travel_ticks=5, capacity=2)
             for name in ("货梯A", "货梯B")]
    building = Building(floors=floors, lift_group=LiftGroup(lifts))
    floor_counts = _scale_floor_counts(total_robots)
    sim = WarehouseBuildingSimulation(
        building, floor_robot_counts=floor_counts, seed=seed,
        rebalance_min_robots_per_floor=1, rebalance_check_interval=20,
        rebalance_cooldown_ticks=40, rebalance_imbalance_margin=0.15,
        rebalance_urgency_weight=0.5, rebalance_trend_weight=1.0, rebalance_history_len=5,
        rebalance_min_battery=35.0,
        inbound_rate_by_floor={k: v * rate_mult for k, v in BASE_INBOUND.items()},
        outbound_rate_by_floor={k: v * rate_mult for k, v in BASE_OUTBOUND.items()},
        transfer_rate=BASE_TRANSFER * rate_mult, transfer_back_rate=BASE_TRANSFER_BACK * rate_mult,
        low_battery_threshold=25.0, battery_check_interval=5, min_battery_to_work=25.0,
    )
    return sim, floor_counts


def metrics(sim, ticks):
    s = sim.summary()
    util = list(s["robot_utilization"].values())
    # 行走中连续被挡不动的最长步数,衡量拥堵程度
    last, streak, max_streak = {}, {}, 0
    for snap in sim.history:
        for (rid, fid, pos, state, _c, _r, _ct, _b) in snap["robots"]:
            if state == "行走中" and last.get(rid) == (fid, pos):
                streak[rid] = streak.get(rid, 0) + 1
                max_streak = max(max_streak, streak[rid])
            else:
                streak[rid] = 0
            last[rid] = (fid, pos)
    n_robots = len(sim.robots)
    return {
        "n_robots": n_robots,
        "tasks_completed": s["tasks_completed"],
        "throughput_per_100": round(s["tasks_completed"] * 100.0 / ticks, 3),
        "throughput_per_robot_per_100": round(s["tasks_completed"] * 100.0 / ticks / n_robots, 4),
        "pending_at_end": s["pending_at_end"],
        "avg_task_duration": s["avg_task_duration_ticks"],
        "mean_utilization": round(sum(util) / len(util), 4) if util else 0.0,
        "max_walk_blocked": max_streak,
        "collision_replans": s["collision_replans"],
        "stranded_events": s["stranded_events"],
    }


def run_cell(total_robots, rate_mult, seeds, ticks=TICKS):
    rows = []
    for sd in seeds:
        sim, floor_counts = build_scaled_sim(total_robots, rate_mult, sd)
        sim.run(n_ticks=ticks)
        rows.append(metrics(sim, ticks))
    agg = {}
    for key in rows[0]:
        vals = [r[key] for r in rows]
        agg[key] = round(sum(vals) / len(vals), 4)
    return agg, _scale_floor_counts(total_robots)


def sweep_counts(robot_counts, seeds, rate_mult=1.0):
    out = []
    for n in robot_counts:
        agg, floor_counts = run_cell(n, rate_mult, seeds)
        agg["floor_counts"] = floor_counts
        out.append(agg)
        print(f"  机器人数={n:>3} 楼层分布={floor_counts}  吞吐/100步={agg['throughput_per_100']:>6}  "
              f"人均吞吐={agg['throughput_per_robot_per_100']:>7}  积压={agg['pending_at_end']:>6}  "
              f"利用率={agg['mean_utilization']:>6}  最长卡顿={agg['max_walk_blocked']:>5}")
    return out


def sweep_demand(rate_mults, seeds, total_robots=8):
    out = []
    for rm in rate_mults:
        agg, floor_counts = run_cell(total_robots, rm, seeds)
        agg["rate_mult"] = rm
        out.append(agg)
        print(f"  到达率倍数={rm:>4} 吞吐/100步={agg['throughput_per_100']:>6}  "
              f"积压={agg['pending_at_end']:>7}  利用率={agg['mean_utilization']:>6}  "
              f"最长卡顿={agg['max_walk_blocked']:>5}  碰撞绕行={agg['collision_replans']:>6}")
    return out


def find_knee(counts_result, threshold=0.05):
    """从人均吞吐的边际变化判断收益递减的拐点:新增机器人带来的边际吞吐提升低于 threshold*当前吞吐 时停止。"""
    knee = None
    for i in range(1, len(counts_result)):
        prev, cur = counts_result[i - 1], counts_result[i]
        marginal = cur["throughput_per_100"] - prev["throughput_per_100"]
        if marginal < threshold * cur["throughput_per_100"] and knee is None:
            knee = cur["n_robots"]
    return knee


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "counts"
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    seeds = list(range(1, 31))

    if which in ("counts", "grid"):
        print("== 固定到达率(1x,即与 make_main_sim 默认相同),扫机器人数 ==")
        counts_res = sweep_counts([4, 6, 8, 10, 12, 15, 18, 22, 26], seeds)
        knee = find_knee(counts_res)
        print(f"收益递减拐点(单台边际吞吐提升<5%):约 {knee} 台" if knee else "扫描范围内未出现明显拐点")
        with open(os.path.join(OUTPUT_DIR, "robot_sweep_counts.json"), "w", encoding="utf-8") as f:
            json.dump({"rate_mult": 1.0, "seeds": seeds, "results": counts_res, "knee_estimate": knee}, f,
                      ensure_ascii=False, indent=2)

    if which in ("demand", "grid"):
        print("\n== 固定机器人数(8台,当前配置),扫到达率倍数 ==")
        demand_res = sweep_demand([0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0], seeds)
        with open(os.path.join(OUTPUT_DIR, "robot_sweep_demand.json"), "w", encoding="utf-8") as f:
            json.dump({"total_robots": 8, "seeds": seeds, "results": demand_res}, f,
                      ensure_ascii=False, indent=2)

    if which not in ("counts", "demand", "grid"):
        print("用法: python robot_sweep.py [counts|demand|grid]")


if __name__ == "__main__":
    main()
