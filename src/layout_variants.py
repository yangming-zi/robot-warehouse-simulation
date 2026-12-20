# -*- coding: utf-8 -*-
"""
布局改动实验(不修改 warehouse.py,只是在旁边写一个新的楼层构造函数做对照)。

当前默认布局(见 build_default_floor)有两处看起来"浪费"或"单一"的地方:
  1. 底部凹槽(第12行)里,充电位/排队位各只占 4 格,凹槽右侧还有 5 格墙('X')完全没用上:
     'XCCCCXQQLQQXXXXX' —— 第 11~14 列闲置。扩容零代价(不改变任何货架/通道,
     纯粹利用已经封死的墙体格)。
  2. 每个货架区块(6 列宽)内部只有"上下"两侧可达(第 3/5/8/11 行的横向主通道),
     没有纵向通道——机器人要去区块中间几列的库位,仍然得先走到区块边缘的那一列,
     再沿货架边走到目标列正上/正下方。这条路径在机器人数多时容易在主通道上扎堆。

本脚本做两个变体,和 output/机器人编制扫描实验记录.md 里发现的"规模化后拥堵是真正
瓶颈"对照验证:
  - more_slots:  凹槽充电位/排队位各从 4 扩到 6(纯additive,无容量代价)。
  - split_aisle: 每个货架区块中间抽掉 1 列做纵向通道,把 6 列宽拆成 3+2 两段
                 (有容量代价:总库位从 72 降到约 60,少 17%)。
  - combo:       以上两者叠加。

用法(在 src 目录下):
    python layout_variants.py            # 跑三个变体在 1x/过载(5x) 两种需求下的对比
"""
import os
import sys
import json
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

from warehouse import Floor                      # noqa: E402
from lift import Lift, LiftGroup                 # noqa: E402
from simulation import Building, WarehouseBuildingSimulation   # noqa: E402

BASE_FLOOR_RATIO = {1: 2, 2: 3, 3: 3}
BASE_INBOUND = {1: 0.02, 2: 0.015, 3: 0.01}
BASE_OUTBOUND = {1: 0.005, 2: 0.02, 3: 0.05}
BASE_TRANSFER = 0.02
BASE_TRANSFER_BACK = 0.005
TICKS = 400


def build_floor(name, kind="raw", variant="baseline"):
    """
    与 build_default_floor 的结构完全一致,差别只在:
      split_aisle: 每个 6 列宽的货架区块中间抽掉 1 列(该范围的中点)做纵向通道;
      more_slots:  凹槽充电位/排队位各从 4 扩到 6。
    """
    split = variant in ("split_aisle", "combo")
    more = variant in ("more_slots", "combo")

    n_rows, n_cols = 13, 16
    floor = Floor(name, n_rows, n_cols)

    def shelf_cols(c0, c1):
        """返回该区块实际要铺货架的列号列表;split 模式下抽掉中点那一列。"""
        cols = list(range(c0, c1 + 1))
        if split:
            mid = cols[len(cols) // 2]        # 6 列时取第 4 个(索引3)=原 c0+3
            cols = [c for c in cols if c != mid]
        return cols

    def add_block(row_start, row_end, c0, c1, prefix):
        cols = shelf_cols(c0, c1)
        n = 0
        for r in range(row_start, row_end + 1):
            for c in cols:
                floor.grid[r][c] = '#'
                loc_id = f"{prefix}-{r}-{c}"
                level = (r + c) % 3
                from warehouse import Location
                floor.locations[loc_id] = Location(loc_id, r, c, level=level)
                n += 1
        return n

    for (c0, c1, tag) in [(1, 6, "A"), (9, 14, "B")]:
        add_block(1, 2, c0, c1, prefix=f"{name}-{tag}")
        add_block(4, 4, c0, c1, prefix=f"{name}-{tag}")
    for (c0, c1, tag) in [(1, 6, "C"), (9, 14, "D")]:
        add_block(7, 7, c0, c1, prefix=f"{name}-{tag}")
        add_block(9, 10, c0, c1, prefix=f"{name}-{tag}")

    floor.add_station("inbound", 0, 0, symbol='I')
    floor.add_station("outbound", 0, n_cols - 1, symbol='O')
    for c in range(n_cols):
        floor.grid[n_rows - 1][c] = 'X'
    lift_col = n_cols // 2
    floor.add_station("lift", n_rows - 1, lift_col, symbol='L')
    lobby_cols = [lift_col - 2, lift_col - 1, lift_col + 1, lift_col + 2]
    charge_cols = [1, 2, 3, 4]
    if more:
        lobby_cols += [lift_col + 5, lift_col + 6]      # 13,14 (原是闲置的 X)
        charge_cols += [lift_col + 3, lift_col + 4]      # 11,12 (原是闲置的 X)
    for c in lobby_cols:
        floor.add_lobby_slot(n_rows - 1, c)
    for c in charge_cols:
        floor.add_charge_slot(n_rows - 1, c)
    floor.stations["charge"] = floor.charge_slots[0]
    return floor


def build_sim(total_robots, rate_mult, seed, variant="baseline"):
    floor_ids = (1, 2, 3)
    floors = {fid: build_floor(f"floor{fid}", kind=str(fid), variant=variant) for fid in floor_ids}
    lifts = [Lift(lift_id=name, floor_ids=list(floor_ids), travel_ticks=5, capacity=2)
             for name in ("货梯A", "货梯B")]
    building = Building(floors=floors, lift_group=LiftGroup(lifts))
    ratio_sum = sum(BASE_FLOOR_RATIO.values())
    raw = {fid: total_robots * r / ratio_sum for fid, r in BASE_FLOOR_RATIO.items()}
    counts = {fid: max(1, int(v)) for fid, v in raw.items()}
    remainder = total_robots - sum(counts.values())
    order = sorted(raw, key=lambda fid: raw[fid] - int(raw[fid]), reverse=True)
    i = 0
    while remainder != 0:
        fid = order[i % len(order)]
        if remainder > 0:
            counts[fid] += 1; remainder -= 1
        elif counts[fid] > 1:
            counts[fid] -= 1; remainder += 1
        i += 1
    sim = WarehouseBuildingSimulation(
        building, floor_robot_counts=counts, seed=seed,
        rebalance_min_robots_per_floor=1, rebalance_check_interval=20,
        rebalance_cooldown_ticks=40, rebalance_imbalance_margin=0.15,
        rebalance_urgency_weight=0.5, rebalance_trend_weight=1.0, rebalance_history_len=5,
        rebalance_min_battery=35.0,
        inbound_rate_by_floor={k: v * rate_mult for k, v in BASE_INBOUND.items()},
        outbound_rate_by_floor={k: v * rate_mult for k, v in BASE_OUTBOUND.items()},
        transfer_rate=BASE_TRANSFER * rate_mult, transfer_back_rate=BASE_TRANSFER_BACK * rate_mult,
        low_battery_threshold=25.0, battery_check_interval=5, min_battery_to_work=25.0,
    )
    return sim, counts


def metrics(sim, ticks):
    s = sim.summary()
    util = list(s["robot_utilization"].values())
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
    total_locs = sum(len(f.locations) for f in sim.building.floors.values())
    return {
        "n_robots": n_robots, "total_locations": total_locs,
        "tasks_completed": s["tasks_completed"],
        "throughput_per_100": round(s["tasks_completed"] * 100.0 / ticks, 3),
        "pending_at_end": s["pending_at_end"],
        "mean_utilization": round(sum(util) / len(util), 4) if util else 0.0,
        "max_walk_blocked": max_streak,
        "collision_replans": s["collision_replans"],
        "collision_yields": s["collision_yields"],
        "charge_denied_no_slot": s["charge_denied_no_slot"],
        "charge_wait_avg_ticks": s["charge_wait_avg_ticks"],
        "stranded_events": s["stranded_events"],
    }


def run_variant(variant, total_robots, rate_mult, seeds, ticks=TICKS):
    rows = []
    for sd in seeds:
        sim, counts = build_sim(total_robots, rate_mult, sd, variant=variant)
        sim.run(n_ticks=ticks)
        rows.append(metrics(sim, ticks))
    agg = {k: round(sum(r[k] for r in rows) / len(rows), 4) for k in rows[0]}
    return agg


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    seeds = list(range(1, 31))
    variants = ["baseline", "more_slots", "split_aisle", "combo"]
    robot_counts = [8, 18, 26]
    rate_mults = {"normal_1x": 1.0, "overload_5x": 5.0}
    out = {}
    for label, rm in rate_mults.items():
        out[label] = {}
        print(f"== {label}(到达率={rm}) ==")
        for n in robot_counts:
            out[label][n] = {}
            for v in variants:
                agg = run_variant(v, n, rm, seeds)
                out[label][n][v] = agg
                print(f"  机器人={n:>3} 变体={v:<12} 库位={agg['total_locations']:>4} "
                      f"吞吐/100步={agg['throughput_per_100']:>7} 积压={agg['pending_at_end']:>7} "
                      f"最长卡顿={agg['max_walk_blocked']:>6} 碰撞绕行={agg['collision_replans']:>7} "
                      f"充电拒绝={agg['charge_denied_no_slot']:>5}")
    with open(os.path.join(OUTPUT_DIR, "layout_variants_results.json"), "w", encoding="utf-8") as f:
        json.dump({"seeds": seeds, "ticks": TICKS, "results": out}, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
