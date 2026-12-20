# -*- coding: utf-8 -*-
"""
低压电器制造工厂园区仿真(五建筑完整版)—— 在三建筑版 `factory_campus.py`
基础上,把原材料仓库楼、成品仓库楼也独立成楼,构成完整链路:

    原材料仓库楼 -> 冲压注塑车间楼 -> 总装车间楼 -> 检测包装楼 -> 成品仓库楼

五栋楼各自独立的 `Building` + `WarehouseBuildingSimulation` + 机器人车队,楼与楼
之间全部用 `InterBuildingRelay` 衔接(和三建筑版的衔接方式完全一致,只是多了
两段)。原材料仓库楼本身不加工,只负责"模拟外部供应商持续送货 + 上架 + 转运
给车间楼"(`RawMaterialInboundSource`);成品仓库楼同理,只负责接收和囤货,
不再有下一步消耗(对应现实中"等客户/下游提货"的状态,这版没有建模提货,只
统计库存)。

不修改 `factory_campus.py`,是独立的新文件,三建筑版仍保留作为更小规模的参考。

用法(在 src 目录下):
    python factory_campus5.py          # 跑一次,打印各楼/各工站统计
    python factory_campus5.py 5        # 跑 5 个种子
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
                     clear_idle_robots_from_stations, station_access_cells, InterBuildingRelay,
                     RawMaterialInboundSource)

TICKS = 1500
ROBOTS = {"raw_wh": 4, "stamp_inject": 12, "assembly": 8, "inspect_pack": 8, "finished_wh": 4}
STAMP_POS, INJECT_POS = (3, 8), (11, 8)
ASSEMBLY_POS = (8, 8)
INSPECT_POS, PACK_POS = (3, 8), (11, 8)


def build_single_floor_building(name, variant="combo"):
    floor = build_floor(name, variant=variant)
    lifts = [Lift(lift_id=f"{name}-电梯", floor_ids=[1], travel_ticks=3, capacity=2)]
    return Building(floors={1: floor}, lift_group=LiftGroup(lifts))


def run_once(seed=1, ticks=TICKS, robots=None):
    robots = robots or ROBOTS
    rng_master = random.Random(seed)

    bld_raw = build_single_floor_building("raw_wh")
    bld_si = build_single_floor_building("stamp_inject")
    bld_asm = build_single_floor_building("assembly")
    bld_ip = build_single_floor_building("inspect_pack")
    bld_fin = build_single_floor_building("finished_wh")

    stamp = Workstation("STAMP-1", floor_id=1, pos=STAMP_POS, cycle_ticks=12,
                        bom={"RM-METAL": 2}, output_sku="PART-METAL", output_qty=3,
                        scrap_rate=0.0, rng=rng_master)
    inject = Workstation("INJECT-1", floor_id=1, pos=INJECT_POS, cycle_ticks=18,
                         bom={"RM-PLASTIC": 2}, output_sku="PART-PLASTIC", output_qty=2,
                         scrap_rate=0.0, rng=rng_master)
    assembly = Workstation("ASSEMBLY-1", floor_id=1, pos=ASSEMBLY_POS, cycle_ticks=30,
                           bom={"PART-METAL": 2, "PART-PLASTIC": 2}, output_sku="BREAKER-WIP",
                           output_qty=1, scrap_rate=0.0, rng=rng_master)
    inspect = Workstation("INSPECT-1", floor_id=1, pos=INSPECT_POS, cycle_ticks=10,
                          bom={"BREAKER-WIP": 1}, output_sku="BREAKER-OK", output_qty=1,
                          scrap_rate=0.03, rng=rng_master)
    pack = Workstation("PACK-1", floor_id=1, pos=PACK_POS, cycle_ticks=8,
                       bom={"BREAKER-OK": 1}, output_sku="BREAKER-PACKED", output_qty=1,
                       scrap_rate=0.0, rng=rng_master)
    stations = [stamp, inject, assembly, inspect, pack]

    sim_raw = WarehouseBuildingSimulation(bld_raw, floor_robot_counts={1: robots["raw_wh"]}, seed=seed,
        inbound_rate_by_floor={1: 0.0}, outbound_rate_by_floor={1: 0.0}, transfer_rate=0.0, transfer_back_rate=0.0)
    sim_si = WarehouseBuildingSimulation(bld_si, floor_robot_counts={1: robots["stamp_inject"]}, seed=seed + 1,
        inbound_rate_by_floor={1: 0.0}, outbound_rate_by_floor={1: 0.0}, transfer_rate=0.0, transfer_back_rate=0.0)
    sim_asm = WarehouseBuildingSimulation(bld_asm, floor_robot_counts={1: robots["assembly"]}, seed=seed + 2,
        inbound_rate_by_floor={1: 0.0}, outbound_rate_by_floor={1: 0.0}, transfer_rate=0.0, transfer_back_rate=0.0)
    sim_ip = WarehouseBuildingSimulation(bld_ip, floor_robot_counts={1: robots["inspect_pack"]}, seed=seed + 3,
        inbound_rate_by_floor={1: 0.0}, outbound_rate_by_floor={1: 0.0}, transfer_rate=0.0, transfer_back_rate=0.0)
    sim_fin = WarehouseBuildingSimulation(bld_fin, floor_robot_counts={1: robots["finished_wh"]}, seed=seed + 4,
        inbound_rate_by_floor={1: 0.0}, outbound_rate_by_floor={1: 0.0}, transfer_rate=0.0, transfer_back_rate=0.0)

    src_raw = RawMaterialInboundSource(bld_raw, floor_id=1, skus=["RM-METAL", "RM-PLASTIC"],
                                       rng=sim_raw.rng, rate=0.08)
    src_stamp = FactoryOrderSource(bld_si, floor_id=1, station=stamp, rng=sim_si.rng, raw_inbound_rate=0.0)
    src_inject = FactoryOrderSource(bld_si, floor_id=1, station=inject, rng=sim_si.rng, raw_inbound_rate=0.0)
    src_assembly = FactoryOrderSource(bld_asm, floor_id=1, station=assembly, rng=sim_asm.rng, raw_inbound_rate=0.0)
    src_inspect = FactoryOrderSource(bld_ip, floor_id=1, station=inspect, rng=sim_ip.rng, raw_inbound_rate=0.0)
    src_pack = FactoryOrderSource(bld_ip, floor_id=1, station=pack, rng=sim_ip.rng, raw_inbound_rate=0.0)

    dock_raw = bld_raw.floors[1].stations["outbound"]
    dock_si = bld_si.floors[1].stations["outbound"]
    dock_asm = bld_asm.floors[1].stations["outbound"]
    dock_ip = bld_ip.floors[1].stations["outbound"]

    relay_rm_metal = InterBuildingRelay(bld_raw, 1, dock_raw, bld_si, 1, "RM-METAL", sim_raw.rng,
                                        transit_ticks=30, batch_qty=8, max_in_flight=3)
    relay_rm_plastic = InterBuildingRelay(bld_raw, 1, dock_raw, bld_si, 1, "RM-PLASTIC", sim_raw.rng,
                                          transit_ticks=30, batch_qty=8, max_in_flight=3)
    relay_metal = InterBuildingRelay(bld_si, 1, dock_si, bld_asm, 1, "PART-METAL", sim_si.rng,
                                     transit_ticks=40, batch_qty=6, max_in_flight=3)
    relay_plastic = InterBuildingRelay(bld_si, 1, dock_si, bld_asm, 1, "PART-PLASTIC", sim_si.rng,
                                       transit_ticks=40, batch_qty=6, max_in_flight=3)
    relay_wip = InterBuildingRelay(bld_asm, 1, dock_asm, bld_ip, 1, "BREAKER-WIP", sim_asm.rng,
                                   transit_ticks=40, batch_qty=6, max_in_flight=3)
    relay_packed = InterBuildingRelay(bld_ip, 1, dock_ip, bld_fin, 1, "BREAKER-PACKED", sim_ip.rng,
                                      transit_ticks=30, batch_qty=6, max_in_flight=3)

    sim_raw.extra_task_source = CombinedOrderSource([src_raw, relay_rm_metal, relay_rm_plastic])
    sim_si.extra_task_source = CombinedOrderSource([src_stamp, src_inject, relay_metal, relay_plastic])
    sim_asm.extra_task_source = CombinedOrderSource([src_assembly, relay_wip])
    sim_ip.extra_task_source = CombinedOrderSource([src_inspect, src_pack, relay_packed])

    stations_si = {1: set(station_access_cells(bld_si.floors[1], STAMP_POS)) |
                       set(station_access_cells(bld_si.floors[1], INJECT_POS))}
    stations_asm = {1: set(station_access_cells(bld_asm.floors[1], ASSEMBLY_POS))}
    stations_ip = {1: set(station_access_cells(bld_ip.floors[1], INSPECT_POS)) |
                       set(station_access_cells(bld_ip.floors[1], PACK_POS))}

    for _ in range(ticks):
        sim_raw.step(); sim_si.step(); sim_asm.step(); sim_ip.step(); sim_fin.step()
        clear_idle_robots_from_stations(sim_si, stations_si)
        clear_idle_robots_from_stations(sim_asm, stations_asm)
        clear_idle_robots_from_stations(sim_ip, stations_ip)
        for st in stations:
            st.step()

    finished_stock = sum(loc.items.count("BREAKER-PACKED") for loc in bld_fin.floors[1].locations.values())
    return {
        "stamp_cycles": stamp.cycles_completed, "inject_cycles": inject.cycles_completed,
        "assembly_cycles": assembly.cycles_completed, "inspect_cycles": inspect.cycles_completed,
        "pack_cycles": pack.cycles_completed,
        "assembly_consumed": dict(assembly.total_consumed), "pack_consumed": dict(pack.total_consumed),
        "inspect_scrapped": inspect.total_scrapped,
        "finished_warehouse_stock": finished_stock,
    }


def main():
    n_seeds = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    for sd in range(1, n_seeds + 1):
        r = run_once(seed=sd)
        print(f"种子{sd}: [原材料仓库楼->冲压注塑车间楼] 冲压{r['stamp_cycles']} 注塑{r['inject_cycles']}  "
              f"[总装车间楼] 总装{r['assembly_cycles']}  "
              f"[检测包装楼] 检测{r['inspect_cycles']}(报废{r['inspect_scrapped']}) 包装{r['pack_cycles']}  "
              f"[成品仓库楼] 库存{r['finished_warehouse_stock']}")


if __name__ == "__main__":
    main()
