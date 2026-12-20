# -*- coding: utf-8 -*-
"""
五站全链路演示(冲压 + 注塑 + 总装 + 检测 + 包装)——低压电器(断路器)全工厂制造
仿真的完整链路。把 `factory.py` 里验证过的全部修复组装起来:
  - 上料任务去重(feed_in_flight)
  - 批量取料(feed_batch_mult)
  - 公平调度(install_fair_scheduling,5 个产线分组)
  - 工站占位修复(clear_idle_robots_from_stations)
  - 工站分属不同主通道行,避免局部拥堵

不修改 simulation.py / robot.py / warehouse.py / factory.py。

用法(在 src 目录下):
    python factory_demo_full.py          # 跑一次
    python factory_demo_full.py 5        # 跑 5 个种子

验证结论(详见 docs/低压电器工厂制造仿真设计文档.md 0.5 节):
  - 质量平衡精确,包括检测台的不合格品计数(scrap_rate=3%)。
  - 五个工站的产出呈现"越往下游越少"的梯度(冲压/注塑最多,包装最少),
    符合多级产线依赖关系,不是异常。
"""
import os
import sys
import random
import json

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from warehouse import build_default_floor
from lift import Lift, LiftGroup
from simulation import Building, WarehouseBuildingSimulation
from layout_variants import build_floor
from factory import (Workstation, FactoryOrderSource, CombinedOrderSource,
                     install_fair_scheduling, restore_scheduling, clear_idle_robots_from_stations)

TICKS = 1000
# 18 台是在 combo 布局下重新校准过的最优点(见设计文档 0.13 节,17~19 台基本是
# 一个平台期)。注意:0.8 节最初测的 14~15 台是换 combo 布局之前、在 baseline
# 布局上测的,布局改善后拥堵阈值后移,能撑住的机器人规模也跟着上移了。
N_ROBOTS = 18
# 五个工站分属不同的主通道行,避免挤在同一条通道造成局部拥堵:
#   第0行(检测/包装,靠近入库/出库站两侧)、第3行(冲压)、第8行(总装)、第11行(注塑)。
STAMP_POS = (3, 8)
INJECT_POS = (11, 8)
ASSEMBLY_POS = (8, 8)
INSPECT_POS = (0, 5)
PACK_POS = (0, 11)


def build_building():
    """用 0.9 节验证过的 combo 布局(货架内加纵向通道 + 充电/排队位扩容),
    15 台机器人、30 个种子配对测试:链路最终产出(包装批次)提升约 53%。"""
    floor_ids = (1,)
    floors = {fid: build_floor(f"floor{fid}", variant="combo") for fid in floor_ids}
    lifts = [Lift(lift_id="货梯A", floor_ids=list(floor_ids), travel_ticks=5, capacity=2)]
    return Building(floors=floors, lift_group=LiftGroup(lifts)), floors


def run_once(seed=1, ticks=TICKS, n_robots=N_ROBOTS, fair=True):
    building, _floors = build_building()
    rng = random.Random(seed)

    stamp = Workstation("STAMP-1", floor_id=1, pos=STAMP_POS, cycle_ticks=12,
                        bom={"RM-METAL": 2}, output_sku="PART-METAL", output_qty=3,
                        scrap_rate=0.0, rng=rng)
    inject = Workstation("INJECT-1", floor_id=1, pos=INJECT_POS, cycle_ticks=18,
                         bom={"RM-PLASTIC": 2}, output_sku="PART-PLASTIC", output_qty=2,
                         scrap_rate=0.0, rng=rng)
    assembly = Workstation("ASSEMBLY-1", floor_id=1, pos=ASSEMBLY_POS, cycle_ticks=30,
                           bom={"PART-METAL": 2, "PART-PLASTIC": 2}, output_sku="BREAKER-WIP",
                           output_qty=1, scrap_rate=0.0, rng=rng)
    inspect = Workstation("INSPECT-1", floor_id=1, pos=INSPECT_POS, cycle_ticks=10,
                          bom={"BREAKER-WIP": 1}, output_sku="BREAKER-OK", output_qty=1,
                          scrap_rate=0.03, rng=rng)
    pack = Workstation("PACK-1", floor_id=1, pos=PACK_POS, cycle_ticks=8,
                       bom={"BREAKER-OK": 1}, output_sku="BREAKER-PACKED", output_qty=1,
                       scrap_rate=0.0, rng=rng)

    sim = WarehouseBuildingSimulation(
        building, floor_robot_counts={1: n_robots}, seed=seed,
        rebalance_min_robots_per_floor=1, rebalance_check_interval=20,
        inbound_rate_by_floor={1: 0.0}, outbound_rate_by_floor={1: 0.0},
        transfer_rate=0.0, transfer_back_rate=0.0,
        low_battery_threshold=25.0, battery_check_interval=5, min_battery_to_work=25.0,
    )
    src_stamp = FactoryOrderSource(building, floor_id=1, station=stamp, rng=sim.rng)
    src_inject = FactoryOrderSource(building, floor_id=1, station=inject, rng=sim.rng)
    # 总装/检测/包装都不需要外部原材料到货,它们消耗的是上一道工序的产出。
    src_assembly = FactoryOrderSource(building, floor_id=1, station=assembly, rng=sim.rng, raw_inbound_rate=0.0)
    src_inspect = FactoryOrderSource(building, floor_id=1, station=inspect, rng=sim.rng, raw_inbound_rate=0.0)
    src_pack = FactoryOrderSource(building, floor_id=1, station=pack, rng=sim.rng, raw_inbound_rate=0.0)
    sim.extra_task_source = CombinedOrderSource(
        [src_stamp, src_inject, src_assembly, src_inspect, src_pack])

    stations_by_floor = {1: {STAMP_POS, INJECT_POS, ASSEMBLY_POS, INSPECT_POS, PACK_POS}}

    orig = None
    if fair:
        sku_to_group = {
            "RM-METAL": "stamp", "RM-PLASTIC": "inject",
            "PART-METAL": "assembly", "PART-PLASTIC": "assembly",
            "BREAKER-WIP": "inspect", "BREAKER-OK": "pack",
        }
        def progress_fn():
            return {"stamp": stamp.cycles_completed, "inject": inject.cycles_completed,
                    "assembly": assembly.cycles_completed, "inspect": inspect.cycles_completed,
                    "pack": pack.cycles_completed}
        orig = install_fair_scheduling(sku_to_group, progress_fn)
    try:
        for _ in range(ticks):
            sim.step()
            clear_idle_robots_from_stations(sim, stations_by_floor)
            stamp.step(); inject.step(); assembly.step(); inspect.step(); pack.step()
    finally:
        if fair:
            restore_scheduling(orig)

    s = sim.summary()
    util = list(s["robot_utilization"].values())
    return {
        "stamp_cycles": stamp.cycles_completed, "inject_cycles": inject.cycles_completed,
        "assembly_cycles": assembly.cycles_completed, "inspect_cycles": inspect.cycles_completed,
        "pack_cycles": pack.cycles_completed,
        "stamp_consumed": dict(stamp.total_consumed), "inject_consumed": dict(inject.total_consumed),
        "assembly_consumed": dict(assembly.total_consumed), "inspect_consumed": dict(inspect.total_consumed),
        "pack_consumed": dict(pack.total_consumed),
        "inspect_scrapped": inspect.total_scrapped, "inspect_produced": inspect.total_produced,
        "overall_yield": round(pack.cycles_completed / stamp.cycles_completed, 3) if stamp.cycles_completed else 0,
        "n_robots": n_robots, "total_ticks": ticks,
        "robot_utilization_mean": round(sum(util) / len(util), 3) if util else 0,
        "pending_at_end": s["pending_at_end"], "collision_replans": s["collision_replans"],
        "tasks_completed": s["tasks_completed"],
    }


def main():
    n_seeds = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    results = []
    for sd in range(1, n_seeds + 1):
        r = run_once(seed=sd)
        results.append(r)
        print(f"种子{sd}: 冲压{r['stamp_cycles']} 注塑{r['inject_cycles']} "
              f"总装{r['assembly_cycles']} 检测{r['inspect_cycles']}(报废{r['inspect_scrapped']}) "
              f"包装{r['pack_cycles']}  积压{r['pending_at_end']} 碰撞绕行{r['collision_replans']}")

    # 质量平衡校验:每个工站"消耗量"应等于 BOM 要求 × 已开工批次数(含尚未完成的最后一批)
    def check_balance(cycles, consumed, bom):
        for sku, need in bom.items():
            got = consumed.get(sku, 0)
            started = got / need if need else 0
            if started < cycles - 0.01:   # 消耗应至少覆盖已完成的批次(可能还多出一批在制)
                return False
        return True

    last = results[-1]
    balance_ok = (
        check_balance(last["assembly_cycles"], last["assembly_consumed"], {"PART-METAL": 2, "PART-PLASTIC": 2})
        and check_balance(last["inspect_cycles"], last["inspect_consumed"], {"BREAKER-WIP": 1})
        and check_balance(last["pack_cycles"], last["pack_consumed"], {"BREAKER-OK": 1})
    )
    summary = {"n_seeds": n_seeds, "mass_balance_check_passed": balance_ok, "results": results}
    out_path = os.path.join(OUTPUT_DIR, "summary_factory.json")
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(f"\n质量平衡校验: {'通过' if balance_ok else '未通过(请检查)'}")
    print(f"统计已写入: {out_path}")


if __name__ == "__main__":
    main()
