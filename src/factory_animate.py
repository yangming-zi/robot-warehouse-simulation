# -*- coding: utf-8 -*-
"""
给低压电器工厂仿真生成动画 GIF(不修改 simulation.py / robot.py / warehouse.py /
factory.py / factory_demo_full.py / factory_visualize.py)。

做法:跑一遍 `factory_demo_full.py` 里验证过的五站链路,驱动循环里每个 tick
额外记一笔"各工站是否在运行"的快照(`Workstation` 本身不是
`WarehouseBuildingSimulation` 的一部分,它的状态不会自动进 `sim.history`),
跑完后交给 `factory_visualize.animate_factory_simulation` 渲染成 GIF。

用法(在 src 目录下):
    python factory_animate.py
输出:
    output/factory_sim.gif
"""
import os
import sys
import random

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
OUTPUT_DIR = os.path.join(HERE, "..", "output")

from warehouse import build_default_floor
from lift import Lift, LiftGroup
from simulation import Building, WarehouseBuildingSimulation
from layout_variants import build_floor
from factory import (Workstation, FactoryOrderSource, CombinedOrderSource,
                     install_fair_scheduling, restore_scheduling, clear_idle_robots_from_stations)
from factory_visualize import animate_factory_simulation

TICKS = 300          # 动画只截取前 300 步,GIF 不会太大
# 18 台是在 combo 布局下重新校准过的最优点(见设计文档 0.13 节,17~19 台基本是
# 一个平台期)。注意:0.8 节最初测的 14~15 台是换 combo 布局之前、在 baseline
# 布局上测的,布局改善后拥堵阈值后移,能撑住的机器人规模也跟着上移了。
N_ROBOTS = 18
STAMP_POS, INJECT_POS, ASSEMBLY_POS = (3, 8), (11, 8), (8, 8)
INSPECT_POS, PACK_POS = (0, 5), (0, 11)


def build_building():
    """用 0.9 节验证过的 combo 布局(货架内加纵向通道 + 充电/排队位扩容),
    链路最终产出(包装批次)实测提升约 53%。"""
    floor_ids = (1,)
    floors = {fid: build_floor(f"floor{fid}", variant="combo") for fid in floor_ids}
    lifts = [Lift(lift_id="货梯A", floor_ids=list(floor_ids), travel_ticks=5, capacity=2)]
    return Building(floors=floors, lift_group=LiftGroup(lifts)), floors


def run_and_record(seed=1, ticks=TICKS, n_robots=N_ROBOTS):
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
    stations = [stamp, inject, assembly, inspect, pack]

    sim = WarehouseBuildingSimulation(
        building, floor_robot_counts={1: n_robots}, seed=seed,
        rebalance_min_robots_per_floor=1, rebalance_check_interval=20,
        inbound_rate_by_floor={1: 0.0}, outbound_rate_by_floor={1: 0.0},
        transfer_rate=0.0, transfer_back_rate=0.0,
        low_battery_threshold=25.0, battery_check_interval=5, min_battery_to_work=25.0,
    )
    src_stamp = FactoryOrderSource(building, floor_id=1, station=stamp, rng=sim.rng)
    src_inject = FactoryOrderSource(building, floor_id=1, station=inject, rng=sim.rng)
    src_assembly = FactoryOrderSource(building, floor_id=1, station=assembly, rng=sim.rng, raw_inbound_rate=0.0)
    src_inspect = FactoryOrderSource(building, floor_id=1, station=inspect, rng=sim.rng, raw_inbound_rate=0.0)
    src_pack = FactoryOrderSource(building, floor_id=1, station=pack, rng=sim.rng, raw_inbound_rate=0.0)
    sim.extra_task_source = CombinedOrderSource(
        [src_stamp, src_inject, src_assembly, src_inspect, src_pack])

    stations_by_floor = {1: {STAMP_POS, INJECT_POS, ASSEMBLY_POS, INSPECT_POS, PACK_POS}}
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

    station_history = []
    try:
        for _ in range(ticks):
            sim.step()
            clear_idle_robots_from_stations(sim, stations_by_floor)
            for st in stations:
                st.step()
            station_history.append({
                "tick": sim.tick,
                "stations": {st.station_id: st.running for st in stations},
            })
    finally:
        restore_scheduling(orig)

    station_meta = {
        "STAMP-1": {"pos": STAMP_POS, "label": "STAMP-1", "floor_id": 1},
        "INJECT-1": {"pos": INJECT_POS, "label": "INJECT-1", "floor_id": 1},
        "ASSEMBLY-1": {"pos": ASSEMBLY_POS, "label": "ASSEMBLY-1", "floor_id": 1},
        "INSPECT-1": {"pos": INSPECT_POS, "label": "INSPECT-1", "floor_id": 1},
        "PACK-1": {"pos": PACK_POS, "label": "PACK-1", "floor_id": 1},
    }
    return sim, station_history, station_meta


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    sim, station_history, station_meta = run_and_record()
    out_path = os.path.join(OUTPUT_DIR, "factory_sim.gif")
    animate_factory_simulation(sim, station_history, station_meta, out_path,
                               every_n_tick=2, fps=8, max_frames=150)
    print("已生成:", out_path)


if __name__ == "__main__":
    main()
