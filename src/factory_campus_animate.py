# -*- coding: utf-8 -*-
"""
驱动"三栋独立建筑"的低压电器工厂园区仿真,生成真实布局的动画 GIF(每栋楼一个
子图,画的是各自真实的货架网格、工站位置、机器人实时位置——不是示意图)。

复用 `factory_campus.py` 里已经验证过的建筑搭建/工站/任务源/跨建筑转运逻辑,
只是额外在每个 tick 记录一次"各工站是否在运行"的快照(Workstation 不属于
WarehouseBuildingSimulation,它的历史不会自动进 sim.history,这一点和之前
`factory_animate.py` 遇到的情况一样)。

用法(在 src 目录下):
    python factory_campus_animate.py          # 生成 output/campus_sim.gif
    python factory_campus_animate.py --static # 只生成静态真实布局图,不生成动画
"""
import os
import sys
import random

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
OUTPUT_DIR = os.path.join(HERE, "..", "output")

from lift import Lift, LiftGroup
from simulation import Building, WarehouseBuildingSimulation
from layout_variants import build_floor
from factory import (Workstation, FactoryOrderSource, CombinedOrderSource,
                     clear_idle_robots_from_stations, station_access_cells, InterBuildingRelay)

# 补充字体兜底:不修改 visualize.py 本身的候选字体列表(它已经列了 Windows/Linux
# 常见的几种),但如果这几种都探测不到(取决于运行这份代码的机器实际装了什么
# 字体),这里再兜底试一次更广的候选,避免中文标签变成方块——只是在本文件里
# 追加 rcParams 配置,不改动 visualize.py 的文件内容。
from matplotlib import font_manager as _fm2
import matplotlib.pyplot as _plt2
_installed2 = {f.name for f in _fm2.fontManager.ttflist}
_fallback_cjk = next((c for c in ["AR PL UMing CN", "Noto Sans CJK SC", "Noto Sans SC",
                                  "WenQuanYi Zen Hei", "Source Han Sans SC"] if c in _installed2), None)
if _fallback_cjk:
    _plt2.rcParams['font.sans-serif'] = [_fallback_cjk] + list(_plt2.rcParams['font.sans-serif'])
    # visualize.py 的 HAS_CJK 是它自己 import 时按自己的候选列表探测出来的,如果
    # 探测时机早于这里的兜底字体生效,HAS_CJK 可能仍是 False,导致标题退回英文
    # (内容仍然完全正确,只是不是中文)。这里既然确认有可用的中文字体了,就把
    # 这个模块级标志位也刷新一下,不是改 visualize.py 文件本身,只是运行期更新
    # 它已经导出的这个变量。
    import factory_campus_visualize as _fcv_mod
    _fcv_mod.HAS_CJK = True
from factory_campus_visualize import draw_campus_static_layout, animate_campus_simulation

ROBOTS = {"stamp_inject": 12, "assembly": 8, "inspect_pack": 8}
STAMP_POS, INJECT_POS = (3, 8), (11, 8)
ASSEMBLY_POS = (8, 8)
INSPECT_POS, PACK_POS = (3, 8), (11, 8)


def build_single_floor_building(name, variant="combo"):
    floor = build_floor(name, variant=variant)
    lifts = [Lift(lift_id=f"{name}-电梯", floor_ids=[1], travel_ticks=3, capacity=2)]
    return Building(floors={1: floor}, lift_group=LiftGroup(lifts))


def setup_campus(seed=1, robots=None):
    """搭好三栋楼+工站+任务源+跨建筑转运,返回供运行循环和可视化共用的对象。"""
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

    return {
        "sims": {"si": sim_si, "asm": sim_asm, "ip": sim_ip},
        "buildings": {"si": bld_si, "asm": bld_asm, "ip": bld_ip},
        "stations": {"si": [stamp, inject], "asm": [assembly], "ip": [inspect, pack]},
        "stations_by_floor": {"si": stations_si, "asm": stations_asm, "ip": stations_ip},
        "all_stations": stations,
    }


def run_with_history(seed=1, ticks=1200, robots=None):
    ctx = setup_campus(seed=seed, robots=robots)
    sims = ctx["sims"]; stations_by_floor = ctx["stations_by_floor"]
    station_history = {"si": [], "asm": [], "ip": []}

    for _ in range(ticks):
        for key in ("si", "asm", "ip"):
            sims[key].step()
            clear_idle_robots_from_stations(sims[key], stations_by_floor[key])
        for st in ctx["all_stations"]:
            st.step()
        for key in ("si", "asm", "ip"):
            tick = sims[key].tick
            running = {st.station_id: st.running for st in ctx["stations"][key]}
            station_history[key].append({"tick": tick, "stations": running})

    return ctx, station_history


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    static_only = "--static" in sys.argv

    ctx = setup_campus(seed=1)
    bld_si, bld_asm, bld_ip = ctx["buildings"]["si"], ctx["buildings"]["asm"], ctx["buildings"]["ip"]
    station_meta_si = {"STAMP-1": {"pos": STAMP_POS, "label": "冲压\nSTAMP-1"},
                       "INJECT-1": {"pos": INJECT_POS, "label": "注塑\nINJECT-1"}}
    station_meta_asm = {"ASSEMBLY-1": {"pos": ASSEMBLY_POS, "label": "总装\nASSEMBLY-1"}}
    station_meta_ip = {"INSPECT-1": {"pos": INSPECT_POS, "label": "检测\nINSPECT-1"},
                       "PACK-1": {"pos": PACK_POS, "label": "包装\nPACK-1"}}

    static_path = os.path.join(OUTPUT_DIR, "campus_real_layout.png")
    draw_campus_static_layout([
        {"title": "冲压注塑车间楼", "floor": bld_si.floors[1], "stations": station_meta_si},
        {"title": "总装车间楼", "floor": bld_asm.floors[1], "stations": station_meta_asm},
        {"title": "检测包装楼", "floor": bld_ip.floors[1], "stations": station_meta_ip},
    ], static_path)
    print("已生成真实布局静态图:", static_path)

    if static_only:
        return

    ticks = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 1200
    ctx2, station_history = run_with_history(seed=1, ticks=ticks)
    sims = ctx2["sims"]

    gif_path = os.path.join(OUTPUT_DIR, "campus_sim.gif")
    animate_campus_simulation([
        {"title": "冲压注塑车间楼", "sim": sims["si"], "station_history": station_history["si"],
         "station_meta": station_meta_si},
        {"title": "总装车间楼", "sim": sims["asm"], "station_history": station_history["asm"],
         "station_meta": station_meta_asm},
        {"title": "检测包装楼", "sim": sims["ip"], "station_history": station_history["ip"],
         "station_meta": station_meta_ip},
    ], gif_path, every_n_tick=4, fps=8, max_frames=120)
    print("已生成仿真动画:", gif_path)


if __name__ == "__main__":
    main()
