# -*- coding: utf-8 -*-
"""
把五建筑低压电器工厂园区仿真导出成单文件 3D 页面 output/campus_3d.html。

不修改原有仓库场景的 3D 引擎(viz3d/scene_template.html / scene_app.js /
export_3d.py),而是复制出一套"多建筑版"引擎:
    viz3d/campus_template.html  (标题、下拉选项占位符、楼层按钮改成单层)
    viz3d/campus_app.js         (把 main/stranded 两个写死场景名换成任意数量
                                  的建筑 key;新增工站 3D 标记 buildStations())

用法(在 src 目录下):
    python export_3d_campus.py                 # 默认 500 步,5 栋楼
    python export_3d_campus.py --ticks 800      # 自定义步数
    python export_3d_campus.py --out 路径.html  # 自定义输出位置

思路和 export_3d.py 完全一致(逐 tick 记录每台机器人的楼层/格子/状态/电量/
是否携货,以及每台货梯的状态),只是五栋楼各自是独立的 Building +
WarehouseBuildingSimulation,每栋楼是一个"场景"(用 3D 页面原有的多场景切换
机制承载,下拉框里的选项从原来写死的"主场景/抛锚演示"变成五栋楼的名字)。

每栋楼只有 1 层,5 栋楼的网格(货架/充电位/排队位布局)实际上完全一样(都是
layout_variants.build_floor(..., variant="combo") 生成的同一套布局),这是
3D 引擎能直接支持"切换场景"的前提——它假设所有场景共用同一套楼层静态几何,
只是机器人位置数据不同。如果以后哪栋楼要换成不同的布局,这个假设就不成立了,
需要先改 campus_app.js 支持按场景重建楼层几何。
"""
import os
import sys
import json
import random
import argparse

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
ROOT = os.path.join(HERE, "..")
VIZ_DIR = os.path.join(ROOT, "viz3d")

from lift import Lift, LiftGroup
from simulation import Building, WarehouseBuildingSimulation
from layout_variants import build_floor
from factory import (Workstation, FactoryOrderSource, CombinedOrderSource,
                     clear_idle_robots_from_stations, station_access_cells, InterBuildingRelay,
                     RawMaterialInboundSource)

STATES = ["空闲", "行走中", "抓取中", "放置中", "等待货梯", "乘梯中", "充电中", "抛锚"]
STATE_INDEX = {name: i for i, name in enumerate(STATES)}

STAMP_POS, INJECT_POS = (3, 8), (11, 8)
ASSEMBLY_POS = (8, 8)
INSPECT_POS, PACK_POS = (3, 8), (11, 8)

BUILD_ORDER = ["raw_wh", "stamp_inject", "assembly", "inspect_pack", "finished_wh"]
TITLES = {"raw_wh": "原材料仓库楼", "stamp_inject": "冲压注塑车间楼", "assembly": "总装车间楼",
         "inspect_pack": "检测包装楼", "finished_wh": "成品仓库楼"}
DESCS = {
    "raw_wh": "外部原材料持续到货入库,再由厂内物流转运到冲压注塑车间楼。",
    "stamp_inject": "冲压 STAMP-1 + 注塑 INJECT-1 两个工站,零件产出经厂内物流送往总装车间楼。",
    "assembly": "总装 ASSEMBLY-1 消耗零件产出半成品,送往检测包装楼。",
    "inspect_pack": "检测 INSPECT-1(3% 报废) + 包装 PACK-1,成品送往成品仓库楼。",
    "finished_wh": "只接收、囤货,不再有下一步消耗(对应等待下游提货的现实状态)。",
}
STATION_META = {
    "raw_wh": [],
    "stamp_inject": [{"id": "STAMP-1", "pos": list(STAMP_POS), "floor": 1, "label": "冲压 STAMP-1", "color": 0x5d4037},
                     {"id": "INJECT-1", "pos": list(INJECT_POS), "floor": 1, "label": "注塑 INJECT-1", "color": 0x00838f}],
    "assembly": [{"id": "ASSEMBLY-1", "pos": list(ASSEMBLY_POS), "floor": 1, "label": "总装 ASSEMBLY-1", "color": 0xef6c00}],
    "inspect_pack": [{"id": "INSPECT-1", "pos": list(INSPECT_POS), "floor": 1, "label": "检测 INSPECT-1", "color": 0x6a1b9a},
                     {"id": "PACK-1", "pos": list(PACK_POS), "floor": 1, "label": "包装 PACK-1", "color": 0x2e7d32}],
    "finished_wh": [],
}


def build_single_floor_building(name, variant="combo"):
    floor = build_floor(name, variant=variant)
    lifts = [Lift(lift_id=f"{name}-电梯", floor_ids=[1], travel_ticks=3, capacity=2)]
    return Building(floors={1: floor}, lift_group=LiftGroup(lifts))


def export_campus_3d(n_ticks=500, seed=1, robots=None):
    robots = robots or {"raw_wh": 4, "stamp_inject": 12, "assembly": 8, "inspect_pack": 8, "finished_wh": 4}
    rng_master = random.Random(seed)

    builds = {k: build_single_floor_building(k) for k in BUILD_ORDER}

    stamp = Workstation("STAMP-1", floor_id=1, pos=STAMP_POS, cycle_ticks=12,
                        bom={"RM-METAL": 2}, output_sku="PART-METAL", output_qty=3, scrap_rate=0.0, rng=rng_master)
    inject = Workstation("INJECT-1", floor_id=1, pos=INJECT_POS, cycle_ticks=18,
                         bom={"RM-PLASTIC": 2}, output_sku="PART-PLASTIC", output_qty=2, scrap_rate=0.0, rng=rng_master)
    assembly = Workstation("ASSEMBLY-1", floor_id=1, pos=ASSEMBLY_POS, cycle_ticks=30,
                           bom={"PART-METAL": 2, "PART-PLASTIC": 2}, output_sku="BREAKER-WIP",
                           output_qty=1, scrap_rate=0.0, rng=rng_master)
    inspect = Workstation("INSPECT-1", floor_id=1, pos=INSPECT_POS, cycle_ticks=10,
                          bom={"BREAKER-WIP": 1}, output_sku="BREAKER-OK", output_qty=1, scrap_rate=0.03, rng=rng_master)
    pack = Workstation("PACK-1", floor_id=1, pos=PACK_POS, cycle_ticks=8,
                       bom={"BREAKER-OK": 1}, output_sku="BREAKER-PACKED", output_qty=1, scrap_rate=0.0, rng=rng_master)
    stations_steps = [stamp, inject, assembly, inspect, pack]

    sims = {}
    for i, k in enumerate(BUILD_ORDER):
        sims[k] = WarehouseBuildingSimulation(
            builds[k], floor_robot_counts={1: robots[k]}, seed=seed + i,
            inbound_rate_by_floor={1: 0.0}, outbound_rate_by_floor={1: 0.0},
            transfer_rate=0.0, transfer_back_rate=0.0)

    src_raw = RawMaterialInboundSource(builds["raw_wh"], floor_id=1, skus=["RM-METAL", "RM-PLASTIC"],
                                       rng=sims["raw_wh"].rng, rate=0.08)
    src_stamp = FactoryOrderSource(builds["stamp_inject"], floor_id=1, station=stamp, rng=sims["stamp_inject"].rng, raw_inbound_rate=0.0)
    src_inject = FactoryOrderSource(builds["stamp_inject"], floor_id=1, station=inject, rng=sims["stamp_inject"].rng, raw_inbound_rate=0.0)
    src_assembly = FactoryOrderSource(builds["assembly"], floor_id=1, station=assembly, rng=sims["assembly"].rng, raw_inbound_rate=0.0)
    src_inspect = FactoryOrderSource(builds["inspect_pack"], floor_id=1, station=inspect, rng=sims["inspect_pack"].rng, raw_inbound_rate=0.0)
    src_pack = FactoryOrderSource(builds["inspect_pack"], floor_id=1, station=pack, rng=sims["inspect_pack"].rng, raw_inbound_rate=0.0)

    dock_raw = builds["raw_wh"].floors[1].stations["outbound"]
    dock_si = builds["stamp_inject"].floors[1].stations["outbound"]
    dock_asm = builds["assembly"].floors[1].stations["outbound"]
    dock_ip = builds["inspect_pack"].floors[1].stations["outbound"]

    relay_rm_metal = InterBuildingRelay(builds["raw_wh"], 1, dock_raw, builds["stamp_inject"], 1, "RM-METAL",
                                        sims["raw_wh"].rng, transit_ticks=30, batch_qty=8, max_in_flight=3)
    relay_rm_plastic = InterBuildingRelay(builds["raw_wh"], 1, dock_raw, builds["stamp_inject"], 1, "RM-PLASTIC",
                                          sims["raw_wh"].rng, transit_ticks=30, batch_qty=8, max_in_flight=3)
    relay_metal = InterBuildingRelay(builds["stamp_inject"], 1, dock_si, builds["assembly"], 1, "PART-METAL",
                                     sims["stamp_inject"].rng, transit_ticks=40, batch_qty=6, max_in_flight=3)
    relay_plastic = InterBuildingRelay(builds["stamp_inject"], 1, dock_si, builds["assembly"], 1, "PART-PLASTIC",
                                       sims["stamp_inject"].rng, transit_ticks=40, batch_qty=6, max_in_flight=3)
    relay_wip = InterBuildingRelay(builds["assembly"], 1, dock_asm, builds["inspect_pack"], 1, "BREAKER-WIP",
                                   sims["assembly"].rng, transit_ticks=40, batch_qty=6, max_in_flight=3)
    relay_packed = InterBuildingRelay(builds["inspect_pack"], 1, dock_ip, builds["finished_wh"], 1, "BREAKER-PACKED",
                                      sims["inspect_pack"].rng, transit_ticks=30, batch_qty=6, max_in_flight=3)

    sims["raw_wh"].extra_task_source = CombinedOrderSource([src_raw, relay_rm_metal, relay_rm_plastic])
    sims["stamp_inject"].extra_task_source = CombinedOrderSource([src_stamp, src_inject, relay_metal, relay_plastic])
    sims["assembly"].extra_task_source = CombinedOrderSource([src_assembly, relay_wip])
    sims["inspect_pack"].extra_task_source = CombinedOrderSource([src_inspect, src_pack, relay_packed])

    stations_si = {1: set(station_access_cells(builds["stamp_inject"].floors[1], STAMP_POS)) |
                       set(station_access_cells(builds["stamp_inject"].floors[1], INJECT_POS))}
    stations_asm = {1: set(station_access_cells(builds["assembly"].floors[1], ASSEMBLY_POS))}
    stations_ip = {1: set(station_access_cells(builds["inspect_pack"].floors[1], INSPECT_POS)) |
                       set(station_access_cells(builds["inspect_pack"].floors[1], PACK_POS))}

    idx_maps = {k: {r.robot_id: i for i, r in enumerate(s.robots)} for k, s in sims.items()}
    frames = {k: [] for k in sims}
    lifts_hist = {k: [] for k in sims}
    meta_hist = {k: [] for k in sims}
    # 每栋楼每个工站逐 tick 的运行状态(1=正在加工,0=空闲/缺料等待),供 3D 页面的
    # 安灯塔灯真实反映仿真状态用,不是装饰性的假数据。按 BUILD_ORDER 里每栋楼实际
    # 有的工站分组。
    station_owner = {"stamp_inject": [stamp, inject], "assembly": [assembly], "inspect_pack": [inspect, pack]}
    station_running_hist = {k: {st.station_id: [] for st in sts} for k, sts in station_owner.items()}

    for _ in range(n_ticks):
        for s in sims.values():
            s.step()
        clear_idle_robots_from_stations(sims["stamp_inject"], stations_si)
        clear_idle_robots_from_stations(sims["assembly"], stations_asm)
        clear_idle_robots_from_stations(sims["inspect_pack"], stations_ip)
        for st in stations_steps:
            st.step()
        for k, sts in station_owner.items():
            for st in sts:
                station_running_hist[k][st.station_id].append(1 if st.running else 0)
        for k, s in sims.items():
            row = []
            for r in s.robots:
                flags = (1 if r.carrying else 0) | (2 if r.is_relocating else 0) | (4 if r.is_charging_trip else 0)
                row += [r.floor_id, r.pos[0], r.pos[1], STATE_INDEX[r.state.value], flags, int(round(r.battery_pct))]
            frames[k].append(row)
            lrow = []
            for lf in s.building.lift_group.lifts:
                mask = 0
                for rider in lf.riders:
                    mask |= 1 << idx_maps[k][rider.robot_id]
                lrow += [lf.current_floor, lf.target_floor or 0, lf.timer, mask]
            lifts_hist[k].append(lrow)
            meta_hist[k].append([len(s.completed_log), len(s.pending_tasks)])

    result = {}
    for k, s in sims.items():
        ids = [r.robot_id for r in s.robots]
        events = []
        for (tt, rid, fid, tid, requeued) in s.strand_events:
            extra = "" if tid is None else (",任务还没取货,重新排队" if requeued else f",已取货的任务#{tid}失败")
            events.append(dict(t=tt - 1, type="strand", robot=idx_maps[k][rid], floor=fid,
                               text=f"{rid} 在 {fid}F 电量耗尽抛锚{extra}"))
        for (tt, rid, fid) in s.rescues:
            events.append(dict(t=tt - 1, type="rescue", robot=idx_maps[k][rid], floor=fid,
                               text=f"{rid} 被救援,拖到 {fid}F 充电位充电"))
        for (tt, rid, fid) in s.battery_manager.charge_trips:
            events.append(dict(t=tt - 1, type="charge", robot=idx_maps[k][rid], floor=fid,
                               text=f"{rid} 电量低,前往 {fid}F 充电位"))
        events.sort(key=lambda e: e["t"])
        summary = s.summary()
        result[k] = dict(
            title=TITLES[k], desc=DESCS[k], ids=ids, n=n_ticks,
            frames=frames[k], lifts=lifts_hist[k], meta=meta_hist[k], events=events,
            travel=s.building.lift_group.travel_ticks,
            grids={"1": ["".join(row) for row in s.building.floors[1].grid]},
            floor_names={"1": TITLES[k] + " 1F"},
            stations=STATION_META[k],
            station_running=station_running_hist.get(k, {}),
            summary={"tasks_completed": len(s.completed_log), "pending_at_end": len(s.pending_tasks),
                     "total_lift_rides": summary.get("total_lift_rides", 0),
                     "total_charge_trips": summary.get("total_charge_trips", 0),
                     "stranded_events": summary.get("stranded_events", 0),
                     "rescues": summary.get("rescues", 0)},
        )

    grids = [tuple(v["grids"]["1"]) for v in result.values()]
    if len(set(grids)) != 1:
        raise SystemExit("五栋楼的网格布局不一致,3D 页面只支持所有场景共用同一套楼层几何。")
    return result


def build_html(data, out_path):
    def read(name):
        with open(os.path.join(VIZ_DIR, name), encoding="utf-8") as f:
            return f.read()
    template = read("campus_template.html")
    options_html = "".join(
        f'<option value="{k}">{data[k]["title"]}({len(data[k]["ids"])} 台,{data[k]["n"]} 步)</option>'
        for k in BUILD_ORDER
    )
    parts = {
        "/*__THREE__*/": read("three.min.js").replace("</script", "<\\/script"),
        "/*__APP__*/": read("campus_app.js"),
        "__DATA__": json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"),
        "__SCN_OPTIONS__": options_html,
    }
    html, i = [], 0
    keys = sorted(parts, key=len, reverse=True)
    while i < len(template):
        for k in keys:
            if template.startswith(k, i):
                html.append(parts[k]); i += len(k); break
        else:
            html.append(template[i]); i += 1
    html = "".join(html)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    return len(html)


def main(argv=None):
    ap = argparse.ArgumentParser(description="导出低压电器工厂园区(五建筑)3D 页面")
    ap.add_argument("--ticks", type=int, default=500)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default=os.path.join(ROOT, "output", "campus_3d.html"))
    args = ap.parse_args(argv)

    data = export_campus_3d(n_ticks=args.ticks, seed=args.seed)
    for k in BUILD_ORDER:
        s = data[k]["summary"]
        print(f"[{data[k]['title']}] {len(data[k]['ids'])} 台机器人, {args.ticks} 步, "
              f"完成任务 {s['tasks_completed']}, 抛锚 {s['stranded_events']}, 救援 {s['rescues']}")
    size = build_html(data, args.out)
    print(f"已生成 {os.path.abspath(args.out)} ({size / 1024:.0f} KB),双击用 Chrome / Edge 打开。")


if __name__ == "__main__":
    main()
