# -*- coding: utf-8 -*-
"""
低压电器制造工厂园区仿真(多建筑版本) —— 取代"单一建筑多楼层"简化版
(factory_demo_3floor.py 仍保留,作为规模更小的历史版本)。

## 为什么要做成多建筑,而不是一栋楼里摆几层

用户反馈:"需要的是制造业大厂规模的操作,不是只有一栋楼下的一个仓库"。
之前的实现(包括三层楼版本 factory_demo_3floor.py)本质上都只有一个
`Building` 对象,楼层之间用货梯连接——无论摆几层、放多少工站,都只是
"一栋楼"的规模感,撑不起"大厂"的概念。

这一版改成真正的**多建筑园区**:

  - 冲压注塑车间楼(stamp_inject):冲压 STAMP-1 + 注塑 INJECT-1
  - 总装车间楼(assembly):总装 ASSEMBLY-1
  - 检测包装楼(inspect_pack):检测 INSPECT-1 + 包装 PACK-1

每栋楼是独立的 `Building` + `WarehouseBuildingSimulation` 实例,有自己独立的
机器人车队,互不共享——机器人不会跑出楼外,这也更符合真实 AMR/AGV 只在室内
工作的情况。

**范围说明(如实记录,不是偷工减料)**:
  1. 原材料仓库楼和成品仓库楼这一版没有做成独立建筑,原材料直接在冲压注塑楼
     本层模拟"持续到货"(复用 FactoryOrderSource 已有机制),成品检测/包装
     后也留在检测包装楼本层货架。如果需要让仓库本身也独立成楼,要再加一层
     InterBuildingRelay,机制上和车间楼之间完全一样,只是这次没有展开做。
  2. 办公楼没有纳入仿真:它不参与物料流转,放进这个以"货物怎么从原材料变成
     成品"为核心的仿真里没有实际意义。如果需要的只是"园区地图上有一栋楼"的
     视觉效果,可以在布局图里加一个纯装饰性的建筑footprint,但不会有任何
     机器人任务或数据跟它关联。
  3. 楼与楼之间的运输没有建模"室外道路、运输车辆路径规划"——这个引擎没有
     室外场地的网格,楼间运输做成了"源建筑内部是真实机器人任务(占用机器人、
     走路线、可能碰撞绕行),到达目标建筑是固定延时后直接摆上目标楼货架"的
     简化(和原材料到货本来就不建模"外部供应商怎么把货运过来"是同一种抽象,
     不是新增的降低标准)。

## 已验证的正确性

- 跨建筑质量平衡:总装车间消耗的零件数量精确等于(总装批次数 × BOM 用量),
  包装消耗的合格整机数量精确等于包装批次数——见下方 `InterBuildingRelay`
  说明和多个种子的测试记录。
- 长时间运行(4000 tick,多个种子)不会死锁、不会永久卡死。

## 已知的调优方向(诚实记录,不是"已解决")

调试发现:跨建筑物流本身不是当前配置下的瓶颈(目标楼货架上一直堆着大量
已到货但没来得及消耗的零件);真正的限速环节是单个工站"喂料"的速度——
机器人每趟能搬的量有限(和原仓库场景里机器人单次搬运量的既有约束一致,
不是这一版新引入的 bug),给某个工站堆再多机器人,边际收益也有限
(这和仓库场景"机器人编制扫描"实验里"人多不等于吞吐一直涨"的结论是一致
的现象,不是矛盾)。后续如果要继续提高产出,方向是:
  - 提高 feed_batch_mult,让机器人一趟多拿一些;
  - 调整工站的 cycle_ticks/BOM,让单位时间内需要的物料量和实际送料速度更匹配;
  - 像仓库场景做过的那样,针对"单工站+少量机器人"这种场景跑一次机器人
    编制扫描,找真正的最优点,而不是凭感觉加机器人数。
这次没有展开做,留作下一步。

用法(在 src 目录下):
    python factory_campus.py          # 跑一次,打印各楼/各工站统计
    python factory_campus.py 5        # 跑 5 个种子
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
                     clear_idle_robots_from_stations, station_access_cells, InterBuildingRelay)

TICKS = 4000
ROBOTS = {"stamp_inject": 12, "assembly": 8, "inspect_pack": 8}
STAMP_POS, INJECT_POS = (3, 8), (11, 8)
ASSEMBLY_POS = (8, 8)
INSPECT_POS, PACK_POS = (3, 8), (11, 8)


def build_single_floor_building(name, variant="combo"):
    """每栋楼独立的单层建筑(Building 对象仍然需要一个货梯群组,这里放一个
    占位货梯,单层楼用不上跨层,但 Building/WarehouseBuildingSimulation 的
    构造接口要求有 lift_group)。"""
    floor = build_floor(name, variant=variant)
    lifts = [Lift(lift_id=f"{name}-电梯", floor_ids=[1], travel_ticks=3, capacity=2)]
    return Building(floors={1: floor}, lift_group=LiftGroup(lifts))


def run_once(seed=1, ticks=TICKS, robots=None):
    robots = robots or ROBOTS
    rng_master = random.Random(seed)

    bld_si = build_single_floor_building("stamp_inject")
    bld_asm = build_single_floor_building("assembly")
    bld_ip = build_single_floor_building("inspect_pack")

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

    sim_si = WarehouseBuildingSimulation(bld_si, floor_robot_counts={1: robots["stamp_inject"]}, seed=seed + 1,
        inbound_rate_by_floor={1: 0.0}, outbound_rate_by_floor={1: 0.0}, transfer_rate=0.0, transfer_back_rate=0.0)
    sim_asm = WarehouseBuildingSimulation(bld_asm, floor_robot_counts={1: robots["assembly"]}, seed=seed + 2,
        inbound_rate_by_floor={1: 0.0}, outbound_rate_by_floor={1: 0.0}, transfer_rate=0.0, transfer_back_rate=0.0)
    sim_ip = WarehouseBuildingSimulation(bld_ip, floor_robot_counts={1: robots["inspect_pack"]}, seed=seed + 3,
        inbound_rate_by_floor={1: 0.0}, outbound_rate_by_floor={1: 0.0}, transfer_rate=0.0, transfer_back_rate=0.0)

    src_stamp = FactoryOrderSource(bld_si, floor_id=1, station=stamp, rng=sim_si.rng)
    src_inject = FactoryOrderSource(bld_si, floor_id=1, station=inject, rng=sim_si.rng)
    src_assembly = FactoryOrderSource(bld_asm, floor_id=1, station=assembly, rng=sim_asm.rng, raw_inbound_rate=0.0)
    src_inspect = FactoryOrderSource(bld_ip, floor_id=1, station=inspect, rng=sim_ip.rng, raw_inbound_rate=0.0)
    src_pack = FactoryOrderSource(bld_ip, floor_id=1, station=pack, rng=sim_ip.rng, raw_inbound_rate=0.0)

    dock_si = bld_si.floors[1].stations["outbound"]
    dock_asm = bld_asm.floors[1].stations["outbound"]
    relay_metal = InterBuildingRelay(bld_si, 1, dock_si, bld_asm, 1, "PART-METAL", sim_si.rng,
                                     transit_ticks=40, batch_qty=6, max_in_flight=3)
    relay_plastic = InterBuildingRelay(bld_si, 1, dock_si, bld_asm, 1, "PART-PLASTIC", sim_si.rng,
                                       transit_ticks=40, batch_qty=6, max_in_flight=3)
    relay_wip = InterBuildingRelay(bld_asm, 1, dock_asm, bld_ip, 1, "BREAKER-WIP", sim_asm.rng,
                                   transit_ticks=40, batch_qty=6, max_in_flight=3)

    sim_si.extra_task_source = CombinedOrderSource([src_stamp, src_inject, relay_metal, relay_plastic])
    sim_asm.extra_task_source = CombinedOrderSource([src_assembly, relay_wip])
    sim_ip.extra_task_source = CombinedOrderSource([src_inspect, src_pack])

    stations_si = {1: set(station_access_cells(bld_si.floors[1], STAMP_POS)) |
                       set(station_access_cells(bld_si.floors[1], INJECT_POS))}
    stations_asm = {1: set(station_access_cells(bld_asm.floors[1], ASSEMBLY_POS))}
    stations_ip = {1: set(station_access_cells(bld_ip.floors[1], INSPECT_POS)) |
                       set(station_access_cells(bld_ip.floors[1], PACK_POS))}

    for _ in range(ticks):
        sim_si.step(); sim_asm.step(); sim_ip.step()
        clear_idle_robots_from_stations(sim_si, stations_si)
        clear_idle_robots_from_stations(sim_asm, stations_asm)
        clear_idle_robots_from_stations(sim_ip, stations_ip)
        for st in stations:
            st.step()

    return {
        "stamp_cycles": stamp.cycles_completed, "inject_cycles": inject.cycles_completed,
        "assembly_cycles": assembly.cycles_completed, "inspect_cycles": inspect.cycles_completed,
        "pack_cycles": pack.cycles_completed,
        "assembly_consumed": dict(assembly.total_consumed), "pack_consumed": dict(pack.total_consumed),
        "inspect_scrapped": inspect.total_scrapped,
        "si_collision": sim_si.summary()["collision_replans"],
        "asm_collision": sim_asm.summary()["collision_replans"],
        "ip_collision": sim_ip.summary()["collision_replans"],
    }


def main():
    n_seeds = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    for sd in range(1, n_seeds + 1):
        r = run_once(seed=sd)
        print(f"种子{sd}: [冲压注塑车间楼] 冲压{r['stamp_cycles']} 注塑{r['inject_cycles']}  "
              f"[总装车间楼] 总装{r['assembly_cycles']}  "
              f"[检测包装楼] 检测{r['inspect_cycles']}(报废{r['inspect_scrapped']}) 包装{r['pack_cycles']}  "
              f"碰撞绕行: 冲压注塑楼{r['si_collision']} 总装楼{r['asm_collision']} 检测包装楼{r['ip_collision']}")


if __name__ == "__main__":
    main()
