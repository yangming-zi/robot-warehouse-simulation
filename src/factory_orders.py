# -*- coding: utf-8 -*-
"""
生产订单驱动的运行模式(不修改 simulation.py / robot.py / warehouse.py /
factory.py / factory_demo_full.py)。

## 为什么要做这个

到 0.13 节为止,工厂场景一直是"固定步数、不设产量目标"的连续满载运转——
这不太像真实工厂。真实场景通常是"接到一张订单,要求产出 N 件,统计做完要多久",
这是对生产计划更有实际意义的指标,而不是"固定时间内做了多少件"。

## 做法

新增 `run_production_order(target_qty, ...)`:跟 `factory_demo_full.run_once`
用的是同一套场景构造(combo 布局、18 台机器人、公平调度、工站占位修复),唯一的
区别是停止条件——不是跑满固定步数,而是跑到"成品(`PACK-1` 产出)达到 target_qty
件"为止(设了 `max_ticks` 安全上限,防止参数不合理时无限跑下去)。

用法(在 src 目录下):
    python factory_orders.py 50          # 下一张"产 50 件"的订单,跑 1 个种子
    python factory_orders.py 50 10       # 同一张订单,跑 10 个种子看交付周期的波动
输出:
    output/summary_production_order.json
"""
import os
import sys
import random
import json

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
OUTPUT_DIR = os.path.join(HERE, "..", "output")

from lift import Lift, LiftGroup
from simulation import Building, WarehouseBuildingSimulation
from layout_variants import build_floor
from factory import (Workstation, FactoryOrderSource, CombinedOrderSource,
                     install_fair_scheduling, restore_scheduling, clear_idle_robots_from_stations)

N_ROBOTS = 18   # 和 factory_demo_full.py / factory_animate.py 保持一致(见设计文档 0.13 节)
STAMP_POS, INJECT_POS, ASSEMBLY_POS = (3, 8), (11, 8), (8, 8)
INSPECT_POS, PACK_POS = (0, 5), (0, 11)


def build_building():
    floor_ids = (1,)
    floors = {fid: build_floor(f"floor{fid}", variant="combo") for fid in floor_ids}
    lifts = [Lift(lift_id="货梯A", floor_ids=list(floor_ids), travel_ticks=5, capacity=2)]
    return Building(floors=floors, lift_group=LiftGroup(lifts)), floors


def run_production_order(target_qty, max_ticks=20000, n_robots=N_ROBOTS, seed=1, fair=True):
    """跑到"成品产出 >= target_qty"为止,返回交付周期(ticks_used)和是否按时完成。"""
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
    orig = install_fair_scheduling(sku_to_group, progress_fn) if fair else None

    ticks_used = max_ticks
    completed_on_time = False
    try:
        for t in range(1, max_ticks + 1):
            sim.step()
            clear_idle_robots_from_stations(sim, stations_by_floor)
            stamp.step(); inject.step(); assembly.step(); inspect.step(); pack.step()
            if pack.total_produced >= target_qty:
                ticks_used = t
                completed_on_time = True
                break
    finally:
        if fair:
            restore_scheduling(orig)

    s = sim.summary()
    return {
        "target_qty": target_qty, "completed_on_time": completed_on_time,
        "ticks_used": ticks_used, "max_ticks": max_ticks,
        "produced": pack.total_produced,
        "stamp_cycles": stamp.cycles_completed, "inject_cycles": inject.cycles_completed,
        "assembly_cycles": assembly.cycles_completed, "inspect_cycles": inspect.cycles_completed,
        "pack_cycles": pack.cycles_completed, "inspect_scrapped": inspect.total_scrapped,
        "pending_at_end": s["pending_at_end"], "n_robots": n_robots,
    }


def main():
    target_qty = int(sys.argv[1]) if len(sys.argv) > 1 else 50
    n_seeds = int(sys.argv[2]) if len(sys.argv) > 2 else 1

    results = []
    for sd in range(1, n_seeds + 1):
        r = run_production_order(target_qty, seed=sd)
        results.append(r)
        status = "按时完成" if r["completed_on_time"] else f"未在{r['max_ticks']}步内完成(已产{r['produced']}件)"
        print(f"种子{sd}: 目标{target_qty}件 -> {status},用时{r['ticks_used']}步"
              f"(检测报废{r['inspect_scrapped']})")

    done = [r for r in results if r["completed_on_time"]]
    if done:
        ticks = [r["ticks_used"] for r in done]
        mean_ticks = sum(ticks) / len(ticks)
        print(f"\n{len(done)}/{n_seeds} 个种子按时完成,交付周期均值 {mean_ticks:.0f} 步"
              f"(范围 {min(ticks)}~{max(ticks)})")
    else:
        print(f"\n{n_seeds} 个种子都没能在 {results[0]['max_ticks']} 步内完成 {target_qty} 件的订单,"
              f"需要调大 max_ticks 或减少目标数量。")

    os.makedirs(OUTPUT_DIR, exist_ok=True)
    out_path = os.path.join(OUTPUT_DIR, "summary_production_order.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"target_qty": target_qty, "n_seeds": n_seeds, "results": results}, f,
                  ensure_ascii=False, indent=2)
    print(f"统计已写入: {out_path}")


if __name__ == "__main__":
    main()
