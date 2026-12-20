# -*- coding: utf-8 -*-
"""
订单全流程方案 Phase 1 编排脚本——把"销售下单→图纸→计划排产"(办公室延时
阶段)、"冲压注塑→总装→检测→包装→入库"(复用 factory_campus5.py 已验证的
五建筑产线)、"出库质检→发货"(新增 ShipmentOrderSource)串成一条完整链路,
用真实的 SalesOrder 对象贯穿全程,产出每张订单的生命周期报告。

范围说明见 sales_order.py 模块顶部和设计文档的订单全流程方案一节:办公室
三阶段是延时抽象,生产→入库这段是"FIFO 占位"近似,出库质检/发货是真实
物理仿真。

用法(在 src 目录下):
    python order_lifecycle_demo.py                  # 默认跑一遍,打印订单报告
    python order_lifecycle_demo.py --orders 5        # 生成 5 张订单
    python order_lifecycle_demo.py --ticks 4000      # 跑够长,等所有订单发完货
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

from lift import Lift, LiftGroup
from simulation import Building, WarehouseBuildingSimulation
from layout_variants import build_floor
from factory import (Workstation, FactoryOrderSource, CombinedOrderSource,
                     clear_idle_robots_from_stations, station_access_cells, InterBuildingRelay,
                     RawMaterialInboundSource, ShipmentOrderSource)
from sales_order import SalesOrder, OrderBacklog

STAMP_POS, INJECT_POS = (3, 8), (11, 8)
ASSEMBLY_POS = (8, 8)
INSPECT_POS, PACK_POS = (3, 8), (11, 8)
QC_POS = (6, 8)
ROBOTS = {"raw_wh": 4, "stamp_inject": 12, "assembly": 8, "inspect_pack": 8, "finished_wh": 6}


def build_single_floor_building(name, variant="combo"):
    floor = build_floor(name, variant=variant)
    lifts = [Lift(lift_id=f"{name}-电梯", floor_ids=[1], travel_ticks=3, capacity=2)]
    return Building(floors={1: floor}, lift_group=LiftGroup(lifts))


def setup_pipeline(seed=1, robots=None):
    robots = robots or ROBOTS
    rng_master = random.Random(seed)

    bld_raw = build_single_floor_building("raw_wh")
    bld_si = build_single_floor_building("stamp_inject")
    bld_asm = build_single_floor_building("assembly")
    bld_ip = build_single_floor_building("inspect_pack")
    bld_fin = build_single_floor_building("finished_wh")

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
    qc = Workstation("OUTBOUND-QC-1", floor_id=1, pos=QC_POS, cycle_ticks=6,
                     bom={"BREAKER-PACKED": 1}, output_sku="BREAKER-OK-TO-SHIP", output_qty=1,
                     scrap_rate=0.01, rng=rng_master)
    stations_steps = [stamp, inject, assembly, inspect, pack, qc]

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

    src_raw = RawMaterialInboundSource(bld_raw, floor_id=1, skus=["RM-METAL", "RM-PLASTIC"], rng=sim_raw.rng, rate=0.08)
    src_stamp = FactoryOrderSource(bld_si, floor_id=1, station=stamp, rng=sim_si.rng, raw_inbound_rate=0.0)
    src_inject = FactoryOrderSource(bld_si, floor_id=1, station=inject, rng=sim_si.rng, raw_inbound_rate=0.0)
    src_assembly = FactoryOrderSource(bld_asm, floor_id=1, station=assembly, rng=sim_asm.rng, raw_inbound_rate=0.0)
    src_inspect = FactoryOrderSource(bld_ip, floor_id=1, station=inspect, rng=sim_ip.rng, raw_inbound_rate=0.0)
    src_pack = FactoryOrderSource(bld_ip, floor_id=1, station=pack, rng=sim_ip.rng, raw_inbound_rate=0.0)

    dock_raw = bld_raw.floors[1].stations["outbound"]
    dock_si = bld_si.floors[1].stations["outbound"]
    dock_asm = bld_asm.floors[1].stations["outbound"]
    dock_ip = bld_ip.floors[1].stations["outbound"]
    dock_fin = bld_fin.floors[1].stations["outbound"]

    relay_rm_metal = InterBuildingRelay(bld_raw, 1, dock_raw, bld_si, 1, "RM-METAL", sim_raw.rng, transit_ticks=30, batch_qty=8, max_in_flight=3)
    relay_rm_plastic = InterBuildingRelay(bld_raw, 1, dock_raw, bld_si, 1, "RM-PLASTIC", sim_raw.rng, transit_ticks=30, batch_qty=8, max_in_flight=3)
    relay_metal = InterBuildingRelay(bld_si, 1, dock_si, bld_asm, 1, "PART-METAL", sim_si.rng, transit_ticks=40, batch_qty=6, max_in_flight=3)
    relay_plastic = InterBuildingRelay(bld_si, 1, dock_si, bld_asm, 1, "PART-PLASTIC", sim_si.rng, transit_ticks=40, batch_qty=6, max_in_flight=3)
    relay_wip = InterBuildingRelay(bld_asm, 1, dock_asm, bld_ip, 1, "BREAKER-WIP", sim_asm.rng, transit_ticks=40, batch_qty=6, max_in_flight=3)
    relay_packed = InterBuildingRelay(bld_ip, 1, dock_ip, bld_fin, 1, "BREAKER-PACKED", sim_ip.rng, transit_ticks=30, batch_qty=6, max_in_flight=3)

    # 订单生命周期追踪:成品仓库楼"入库上架"完成的时刻,靠在主循环里监测
    # 货架上 BREAKER-PACKED 总量的变化来判断有没有新到货(见 run() 里的
    # cur_wh_stock 增量计算),喂给 OrderBacklog 做 FIFO 占位记账。这里不需要
    # 改动 InterBuildingRelay 本身,保持它原来验证过的逻辑不变。
    backlog = OrderBacklog()

    sim_raw.extra_task_source = CombinedOrderSource([src_raw, relay_rm_metal, relay_rm_plastic])
    sim_si.extra_task_source = CombinedOrderSource([src_stamp, src_inject, relay_metal, relay_plastic])
    sim_asm.extra_task_source = CombinedOrderSource([src_assembly, relay_wip])

    shipped_events = []
    def on_shipped(qty, tick):
        shipped_events.append((qty, tick))

    src_ship = ShipmentOrderSource(bld_fin, floor_id=1, qc_station=qc, rng=sim_fin.rng, dock_cell=dock_fin,
                                   on_shipped=on_shipped)
    sim_ip.extra_task_source = CombinedOrderSource([src_inspect, src_pack, relay_packed])
    sim_fin.extra_task_source = src_ship

    stations_si = {1: set(station_access_cells(bld_si.floors[1], STAMP_POS)) |
                       set(station_access_cells(bld_si.floors[1], INJECT_POS))}
    stations_asm = {1: set(station_access_cells(bld_asm.floors[1], ASSEMBLY_POS))}
    stations_ip = {1: set(station_access_cells(bld_ip.floors[1], INSPECT_POS)) |
                       set(station_access_cells(bld_ip.floors[1], PACK_POS))}
    stations_fin = {1: set(station_access_cells(bld_fin.floors[1], QC_POS))}

    return {
        "sims": {"raw_wh": sim_raw, "stamp_inject": sim_si, "assembly": sim_asm,
                 "inspect_pack": sim_ip, "finished_wh": sim_fin},
        "clear_idle": {"stamp_inject": stations_si, "assembly": stations_asm,
                       "inspect_pack": stations_ip, "finished_wh": stations_fin},
        "stations_steps": stations_steps,
        "relay_packed": relay_packed,
        "backlog": backlog,
        "shipped_events": shipped_events,
        "bld_fin": bld_fin,
    }


def run(n_ticks=4000, n_orders=5, seed=1, order_interval=(80, 160)):
    ctx = setup_pipeline(seed=seed)
    sims = ctx["sims"]; clear_idle = ctx["clear_idle"]; stations_steps = ctx["stations_steps"]
    relay_packed = ctx["relay_packed"]; backlog = ctx["backlog"]; shipped_events = ctx["shipped_events"]

    rng_orders = random.Random(seed + 100)
    orders = []
    next_order_tick = 0
    order_idx = 0
    pending_shipment_queue = []   # 已 warehouse_ready、还没发完货的订单,按下达顺序

    prev_wh_stock = 0

    for t in range(1, n_ticks + 1):
        # 1) 按节奏生成新订单
        if order_idx < n_orders and t >= next_order_tick:
            order_idx += 1
            qty = rng_orders.choice([10, 15, 20, 25])
            order = SalesOrder(f"ORD-{order_idx:04d}", "MCB-6A", qty, created_tick=t, rng=rng_orders)
            orders.append(order)
            lo, hi = order_interval
            next_order_tick = t + rng_orders.randint(lo, hi)

        # 2) 推进办公室阶段
        for order in orders:
            prev_stage = order.stage
            order.step(t)
            if prev_stage != "production" and order.stage == "production" and order.fifo_start is None:
                backlog.register(order, t)
                pending_shipment_queue.append(order)

        # 3) 仿真主循环(复用 factory_campus5 已验证的推进顺序)
        for s in sims.values():
            s.step()
        for key, cells in clear_idle.items():
            clear_idle_robots_from_stations(sims[key], cells)
        for st in stations_steps:
            st.step()

        # 4) 成品仓库楼库存变化量,喂给 OrderBacklog(FIFO 占位记账)
        cur_wh_stock = sum(l.items.count("BREAKER-PACKED") for l in ctx["bld_fin"].floors[1].locations.values())
        delta = cur_wh_stock - prev_wh_stock
        if delta > 0:
            backlog.on_received(delta, t)
        prev_wh_stock = cur_wh_stock

        # 5) 发货事件分配给订单(FIFO:先下达的订单先拿到发货数量)
        while shipped_events:
            qty, ship_tick = shipped_events.pop(0)
            remaining = qty
            while remaining > 0 and pending_shipment_queue:
                order = pending_shipment_queue[0]
                need = order.qty - order.shipped_qty
                take = min(need, remaining)
                order.shipped_qty += take
                remaining -= take
                if order.shipped_qty >= order.qty:
                    order.mark_stage("shipped", ship_tick)
                    pending_shipment_queue.pop(0)

        if order_idx >= n_orders and all(o.stage == "shipped" for o in orders):
            break

    return orders


def main(argv=None):
    ap = argparse.ArgumentParser(description="订单全流程仿真(Phase 1)")
    ap.add_argument("--ticks", type=int, default=4000)
    ap.add_argument("--orders", type=int, default=5)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--out", default=os.path.join(ROOT, "output", "order_lifecycle_report.json"))
    args = ap.parse_args(argv)

    orders = run(n_ticks=args.ticks, n_orders=args.orders, seed=args.seed)
    reports = [o.lifecycle_report() for o in orders]
    for r in reports:
        print(f"{r['order_id']}: 数量{r['qty']}  阶段轨迹={r['timestamps']}  总耗时={r['total_ticks']}  "
              f"已发货{r['shipped_qty']}/{r['qty']}")
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(reports, f, ensure_ascii=False, indent=2)
    print("已生成", os.path.abspath(args.out))


if __name__ == "__main__":
    main()
