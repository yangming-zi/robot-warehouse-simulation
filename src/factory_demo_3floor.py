# -*- coding: utf-8 -*-
"""
三层楼厂房演示(冲压+注塑在1F，总装在2F，检测+包装在3F)——按设计文档第3节
最初的规划,用真正的多楼层 + 跨层货梯取代之前"五个工站全挤在一层"的简化版本
(见设计文档"多楼层厂房"小节的发现和动机)。

不修改 simulation.py / robot.py / warehouse.py / factory.py / layout_variants.py。

楼层分工:
  1F 原材料仓 + 冲压车间 + 注塑车间(两个工站,产出零件暂存在本层货架)
  2F 总装车间(消耗 1F 转运过来的零件,产出半成品暂存在本层货架)
  3F 检测车间 + 包装车间(消耗 2F 转运过来的半成品)

跨层衔接用新增的 `RelayOrderSource`:工站产出先留在本层货架,由转运任务源
定期检查、搬到下一层的货架,下一层工站再按正常"上料"流程取用——复用仓库
场景 `inter_floor_transfer` 任务乘梯的原生支持,不需要额外写乘梯代码。

用法(在 src 目录下):
    python factory_demo_3floor.py          # 跑一次,打印各工站统计
    python factory_demo_3floor.py 5        # 跑 5 个种子
"""
import os
import sys
import random

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from lift import Lift, LiftGroup
from simulation import Building, WarehouseBuildingSimulation
from layout_variants import build_floor
from factory import (Workstation, FactoryOrderSource, CombinedOrderSource,
                     install_fair_scheduling, restore_scheduling,
                     clear_idle_robots_from_stations, station_access_cells, RelayOrderSource)

TICKS = 3000
# 18 台机器人按三层分工粗分(1F 两个工站较忙、分配多一些)
ROBOTS_BY_FLOOR = {1: 8, 2: 6, 3: 6}
STAMP_POS, INJECT_POS = (3, 8), (11, 8)     # 1F
ASSEMBLY_POS = (8, 8)                        # 2F
INSPECT_POS, PACK_POS = (0, 5), (0, 11)      # 3F


def build_building():
    floor_ids = (1, 2, 3)
    floors = {fid: build_floor(f"floor{fid}", variant="combo") for fid in floor_ids}
    lifts = [Lift(lift_id="货梯A", floor_ids=list(floor_ids), travel_ticks=5, capacity=2),
            Lift(lift_id="货梯B", floor_ids=list(floor_ids), travel_ticks=5, capacity=2)]
    return Building(floors=floors, lift_group=LiftGroup(lifts)), floors


def run_once(seed=1, ticks=TICKS, robots_by_floor=None, fair=True):
    building, floors = build_building()
    rng = random.Random(seed)
    robots_by_floor = robots_by_floor or ROBOTS_BY_FLOOR

    stamp = Workstation("STAMP-1", floor_id=1, pos=STAMP_POS, cycle_ticks=12,
                        bom={"RM-METAL": 2}, output_sku="PART-METAL", output_qty=3,
                        scrap_rate=0.0, rng=rng)
    inject = Workstation("INJECT-1", floor_id=1, pos=INJECT_POS, cycle_ticks=18,
                         bom={"RM-PLASTIC": 2}, output_sku="PART-PLASTIC", output_qty=2,
                         scrap_rate=0.0, rng=rng)
    assembly = Workstation("ASSEMBLY-1", floor_id=2, pos=ASSEMBLY_POS, cycle_ticks=30,
                           bom={"PART-METAL": 2, "PART-PLASTIC": 2}, output_sku="BREAKER-WIP",
                           output_qty=1, scrap_rate=0.0, rng=rng)
    inspect = Workstation("INSPECT-1", floor_id=3, pos=INSPECT_POS, cycle_ticks=10,
                          bom={"BREAKER-WIP": 1}, output_sku="BREAKER-OK", output_qty=1,
                          scrap_rate=0.03, rng=rng)
    pack = Workstation("PACK-1", floor_id=3, pos=PACK_POS, cycle_ticks=8,
                       bom={"BREAKER-OK": 1}, output_sku="BREAKER-PACKED", output_qty=1,
                       scrap_rate=0.0, rng=rng)
    stations = [stamp, inject, assembly, inspect, pack]

    sim = WarehouseBuildingSimulation(
        building, floor_robot_counts=robots_by_floor, seed=seed,
        rebalance_min_robots_per_floor=1, rebalance_check_interval=20,
        inbound_rate_by_floor={1: 0.0, 2: 0.0, 3: 0.0}, outbound_rate_by_floor={1: 0.0, 2: 0.0, 3: 0.0},
        transfer_rate=0.0, transfer_back_rate=0.0,
        low_battery_threshold=25.0, battery_check_interval=5, min_battery_to_work=25.0,
    )
    src_stamp = FactoryOrderSource(building, floor_id=1, station=stamp, rng=sim.rng)
    src_inject = FactoryOrderSource(building, floor_id=1, station=inject, rng=sim.rng)
    src_assembly = FactoryOrderSource(building, floor_id=2, station=assembly, rng=sim.rng, raw_inbound_rate=0.0)
    src_inspect = FactoryOrderSource(building, floor_id=3, station=inspect, rng=sim.rng, raw_inbound_rate=0.0)
    src_pack = FactoryOrderSource(building, floor_id=3, station=pack, rng=sim.rng, raw_inbound_rate=0.0)
    # 跨楼层转运:1F 零件 -> 2F 给总装用;2F 半成品 -> 3F 给检测用
    relay_metal = RelayOrderSource(building, from_floor=1, to_floor=2, sku="PART-METAL", rng=sim.rng)
    relay_plastic = RelayOrderSource(building, from_floor=1, to_floor=2, sku="PART-PLASTIC", rng=sim.rng)
    relay_wip = RelayOrderSource(building, from_floor=2, to_floor=3, sku="BREAKER-WIP", rng=sim.rng)
    sim.extra_task_source = CombinedOrderSource(
        [src_stamp, src_inject, src_assembly, src_inspect, src_pack, relay_metal, relay_plastic, relay_wip])

    stations_by_floor = {
        1: set(station_access_cells(floors[1], STAMP_POS)) | set(station_access_cells(floors[1], INJECT_POS)),
        2: set(station_access_cells(floors[2], ASSEMBLY_POS)),
        3: set(station_access_cells(floors[3], INSPECT_POS)) | set(station_access_cells(floors[3], PACK_POS)),
    }
    sku_to_group = {
        "RM-METAL": "stamp", "RM-PLASTIC": "inject",
        "PART-METAL": "assembly", "PART-PLASTIC": "assembly",
        "BREAKER-WIP": "inspect", "BREAKER-OK": "pack",
    }
    def progress_fn():
        return {"stamp": stamp.cycles_completed, "inject": inject.cycles_completed,
                "assembly": assembly.cycles_completed, "inspect": inspect.cycles_completed,
                "pack": pack.cycles_completed}
    orig = install_fair_scheduling(sku_to_group, progress_fn) if fair else None
    try:
        for _ in range(ticks):
            sim.step()
            clear_idle_robots_from_stations(sim, stations_by_floor)
            for st in stations:
                st.step()
    finally:
        if fair:
            restore_scheduling(orig)

    s = sim.summary()
    return {
        "stamp_cycles": stamp.cycles_completed, "inject_cycles": inject.cycles_completed,
        "assembly_cycles": assembly.cycles_completed, "inspect_cycles": inspect.cycles_completed,
        "pack_cycles": pack.cycles_completed,
        "assembly_consumed": dict(assembly.total_consumed), "pack_consumed": dict(pack.total_consumed),
        "inspect_scrapped": inspect.total_scrapped,
        "pending_at_end": s["pending_at_end"], "collision_replans": s["collision_replans"],
        "total_lift_rides": s["total_lift_rides"],
    }


def main():
    n_seeds = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    for sd in range(1, n_seeds + 1):
        r = run_once(seed=sd)
        print(f"种子{sd}: 1F冲压{r['stamp_cycles']} 1F注塑{r['inject_cycles']} "
              f"2F总装{r['assembly_cycles']} 3F检测{r['inspect_cycles']}(报废{r['inspect_scrapped']}) "
              f"3F包装{r['pack_cycles']}  乘梯{r['total_lift_rides']}次  "
              f"积压{r['pending_at_end']} 碰撞绕行{r['collision_replans']}")


if __name__ == "__main__":
    main()
