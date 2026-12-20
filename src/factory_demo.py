# -*- coding: utf-8 -*-
"""
三站链路演示(冲压 + 注塑 + 总装),把 factory.py 里验证过的两处修复
(公平调度 `install_fair_scheduling` + 工站摆位分属不同主通道行)组装成一个可直接
运行的最小示例。不修改 simulation.py / robot.py / warehouse.py / factory.py。

用法(在 src 目录下):
    python factory_demo.py          # 跑一次,打印三个工站的批次/消耗/产出统计
    python factory_demo.py 5        # 跑 5 个种子,看稳定性

验证结论(详见 docs/低压电器工厂制造仿真设计文档.md 0.1~0.3 节):
  - 质量平衡精确:总装消耗的 PART-METAL / PART-PLASTIC 始终按 BOM 的 2:2 配比,
    和总装自己的批次数吻合,没有跨工站串料。
  - 公平调度(`install_fair_scheduling`)把两条供应产线(冲压/注塑)的产出失衡比
    从均值 1.36 压到 1.07。
  - 工站摆到不同的主通道行(而不是同一条通道挤在一起)能把碰撞绕行降低约 26%。
"""
import os
import sys
import random

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from warehouse import build_default_floor
from lift import Lift, LiftGroup
from simulation import Building, WarehouseBuildingSimulation
from factory import (Workstation, FactoryOrderSource, CombinedOrderSource,
                     install_fair_scheduling, restore_scheduling, clear_idle_robots_from_stations)

TICKS = 800
N_ROBOTS = 8
# 三个工站分属不同的主通道行(第3/8/11行),避免挤在同一条通道造成局部拥堵。
STAMP_POS = (3, 8)
INJECT_POS = (11, 8)
ASSEMBLY_POS = (8, 8)


def build_building():
    floor_ids = (1,)
    floors = {fid: build_default_floor(f"floor{fid}", kind=str(fid)) for fid in floor_ids}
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

    sim = WarehouseBuildingSimulation(
        building, floor_robot_counts={1: n_robots}, seed=seed,
        rebalance_min_robots_per_floor=1, rebalance_check_interval=20,
        inbound_rate_by_floor={1: 0.0}, outbound_rate_by_floor={1: 0.0},
        transfer_rate=0.0, transfer_back_rate=0.0,
        low_battery_threshold=25.0, battery_check_interval=5, min_battery_to_work=25.0,
    )
    src_stamp = FactoryOrderSource(building, floor_id=1, station=stamp, rng=sim.rng)
    src_inject = FactoryOrderSource(building, floor_id=1, station=inject, rng=sim.rng)
    # 总装线不需要外部原材料到货,它消耗的是冲压/注塑产出、已经存在仓库里的零件。
    src_assembly = FactoryOrderSource(building, floor_id=1, station=assembly, rng=sim.rng,
                                      raw_inbound_rate=0.0)
    sim.extra_task_source = CombinedOrderSource([src_stamp, src_inject, src_assembly])

    orig = None
    if fair:
        sku_to_group = {
            "RM-METAL": "stamp", "RM-PLASTIC": "inject",
            "PART-METAL": "assembly", "PART-PLASTIC": "assembly", "BREAKER-WIP": "assembly",
        }
        def progress_fn():
            return {"stamp": stamp.cycles_completed, "inject": inject.cycles_completed,
                    "assembly": assembly.cycles_completed}
        orig = install_fair_scheduling(sku_to_group, progress_fn)
    stations_by_floor = {1: {STAMP_POS, INJECT_POS, ASSEMBLY_POS}}
    try:
        for _ in range(ticks):
            sim.step()
            clear_idle_robots_from_stations(sim, stations_by_floor)
            stamp.step(); inject.step(); assembly.step()
    finally:
        if fair:
            restore_scheduling(orig)

    s = sim.summary()
    return {
        "stamp_cycles": stamp.cycles_completed, "inject_cycles": inject.cycles_completed,
        "assembly_cycles": assembly.cycles_completed,
        "stamp_produced": stamp.total_produced, "inject_produced": inject.total_produced,
        "assembly_produced": assembly.total_produced,
        "assembly_consumed": dict(assembly.total_consumed),
        "pending_at_end": s["pending_at_end"], "collision_replans": s["collision_replans"],
    }


def main():
    n_seeds = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    for sd in range(1, n_seeds + 1):
        r = run_once(seed=sd)
        print(f"种子{sd}: 冲压{r['stamp_cycles']}批 注塑{r['inject_cycles']}批 "
              f"总装{r['assembly_cycles']}批(消耗{r['assembly_consumed']})  "
              f"积压{r['pending_at_end']} 碰撞绕行{r['collision_replans']}")


if __name__ == "__main__":
    main()
