# -*- coding: utf-8 -*-
"""
订单全流程方案 Phase 3 —— 在 Phase 2(0.23 节)基础上接入:
  1) 多订单并发优先级插队(src/sales_order_priority.py,新文件,新增)
  2) 产能不足排队可视化所需的数据(其实 Phase 1/2 已经在记录 meta=[完成数,
     待分配数] 了,这里不需要额外加字段,前端直接复用)
  3) 出库质检工站的专属 3D 标记(给 STATION_META 里的 QC 工站加 kind:"qc"
     字段,前端按这个字段单独渲染,不影响其他工站)

不改动 Phase 1/2 任何已验证文件(order_lifecycle_demo.py / sales_order.py /
factory.py / export_3d_campus.py / export_3d_campus_orders.py 都未改动)。
产出 output/campus_3d_orders_priority.html,和 Phase 2 的
output/campus_3d_orders.html 并存,互不影响。

用法(在 src 目录下):
    python export_3d_campus_orders_priority.py                 # 默认 6 张订单,6000 步
    python export_3d_campus_orders_priority.py --orders 8 --ticks 8000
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

from factory import clear_idle_robots_from_stations
from sales_order import SalesOrder
from sales_order_priority import PriorityOrderBacklog, priority_insert_ship_queue, PRIORITY_LABELS
from order_lifecycle_demo import setup_pipeline, QC_POS
from export_3d_campus import (
    STATES, STATE_INDEX, BUILD_ORDER, TITLES, DESCS,
    STATION_META as BASE_STATION_META,
)

STATION_META = {k: list(v) for k, v in BASE_STATION_META.items()}
STATION_META["finished_wh"] = [
    {"id": "OUTBOUND-QC-1", "pos": list(QC_POS), "floor": 1,
     "label": "出库质检 OUTBOUND-QC-1", "color": 0xc62828, "kind": "qc"},
]

STAGE_LABELS = {
    "sales_review": "销售审核", "drawing": "图纸设计", "planning": "计划排产",
    "production": "生产中(跨厂区)", "warehouse_ready": "已入库待发货", "shipped": "已发货",
}


def export_campus_3d_orders_priority(n_ticks=6000, n_orders=6, seed=1,
                                      order_interval=(80, 160), priority_every=3, robots=None):
    ctx = setup_pipeline(seed=seed, robots=robots)
    sims = ctx["sims"]
    clear_idle = ctx["clear_idle"]
    stations_steps = ctx["stations_steps"]
    bld_fin = ctx["bld_fin"]
    shipped_events = ctx["shipped_events"]
    # 用支持优先级插队的簿记替换 Phase 1 默认的纯 FIFO 簿记,其余搭建完全复用
    backlog = PriorityOrderBacklog()

    st_by_id = {s.station_id: s for s in stations_steps}
    station_owner = {
        "stamp_inject": [st_by_id["STAMP-1"], st_by_id["INJECT-1"]],
        "assembly": [st_by_id["ASSEMBLY-1"]],
        "inspect_pack": [st_by_id["INSPECT-1"], st_by_id["PACK-1"]],
        "finished_wh": [st_by_id["OUTBOUND-QC-1"]],
    }
    dock_fin = bld_fin.floors[1].stations["outbound"]

    idx_maps = {k: {r.robot_id: i for i, r in enumerate(s.robots)} for k, s in sims.items()}
    frames = {k: [] for k in sims}
    lifts_hist = {k: [] for k in sims}
    meta_hist = {k: [] for k in sims}
    station_running_hist = {k: {st.station_id: [] for st in sts} for k, sts in station_owner.items()}
    cum_received_hist = []
    all_ship_events = []

    rng_orders = random.Random(seed + 100)
    orders = []
    next_order_tick = 0
    order_idx = 0
    pending_shipment_queue = []
    prev_wh_stock = 0
    actual_ticks = 0

    for t in range(1, n_ticks + 1):
        actual_ticks = t
        if order_idx < n_orders and t >= next_order_tick:
            order_idx += 1
            qty = rng_orders.choice([10, 15, 20, 25])
            order = SalesOrder(f"ORD-{order_idx:04d}", "MCB-6A", qty, created_tick=t, rng=rng_orders)
            # 演示用的简单规则:每 priority_every 张给一张"加急"订单,不代表任何
            # 真实业务优先级来源,只是为了能在仿真里看到插队效果。
            order.priority = 1 if (order_idx % priority_every == 0) else 2
            orders.append(order)
            lo, hi = order_interval
            next_order_tick = t + rng_orders.randint(lo, hi)

        for order in orders:
            prev_stage = order.stage
            order.step(t)
            if prev_stage != "production" and order.stage == "production" and order.fifo_start is None:
                backlog.register(order, t)
                priority_insert_ship_queue(pending_shipment_queue, order)

        for s in sims.values():
            s.step()
        for key, cells in clear_idle.items():
            clear_idle_robots_from_stations(sims[key], cells)
        for st in stations_steps:
            st.step()
        for key, sts in station_owner.items():
            for st in sts:
                station_running_hist[key][st.station_id].append(1 if st.running else 0)

        cur_wh_stock = sum(l.items.count("BREAKER-PACKED") for l in bld_fin.floors[1].locations.values())
        delta = cur_wh_stock - prev_wh_stock
        if delta > 0:
            backlog.on_received(delta, t)
        prev_wh_stock = cur_wh_stock
        cum_received_hist.append(backlog.cumulative_received)

        while shipped_events:
            qty, ship_tick = shipped_events.pop(0)
            all_ship_events.append([ship_tick, qty])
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

        if order_idx >= n_orders and all(o.stage == "shipped" for o in orders):
            break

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
        # 每栋楼自己的"待分配任务数"历史最大值,供前端把排队高度归一化(不同楼天然
        # 规模不同,统一用一个固定刻度会让小规模的楼看不出变化)。
        pend_series = [m[1] for m in meta_hist[k]]
        result[k] = dict(
            title=TITLES[k], desc=DESCS[k], ids=ids, n=actual_ticks,
            frames=frames[k], lifts=lifts_hist[k], meta=meta_hist[k], events=events,
            travel=s.building.lift_group.travel_ticks,
            grids={"1": ["".join(row) for row in s.building.floors[1].grid]},
            floor_names={"1": TITLES[k] + " 1F"},
            stations=STATION_META[k],
            station_running=station_running_hist.get(k, {}),
            pend_max=max(pend_series) if pend_series else 0,
            summary={"tasks_completed": len(s.completed_log), "pending_at_end": len(s.pending_tasks),
                     "total_lift_rides": summary.get("total_lift_rides", 0),
                     "total_charge_trips": summary.get("total_charge_trips", 0),
                     "stranded_events": summary.get("stranded_events", 0),
                     "rescues": summary.get("rescues", 0)},
        )

    grids = [tuple(v["grids"]["1"]) for v in result.values()]
    if len(set(grids)) != 1:
        raise SystemExit("五栋楼的网格布局不一致,3D 页面只支持所有场景共用同一套楼层几何。")

    orders_meta = []
    for order in orders:
        stage_events = [[t, s] for s, t in order.timestamps.items()]
        orders_meta.append({
            "id": order.order_id, "sku": order.sku, "qty": order.qty,
            "created_tick": order.created_tick, "stage_events": stage_events,
            "fifo_start": order.fifo_start, "fifo_target": order.fifo_target,
            "shipped_qty": order.shipped_qty, "scrapped_qty": order.scrapped_qty,
            "completed": order.stage == "shipped",
            "priority": getattr(order, "priority", 2),
        })

    orders_payload = {
        "orders": orders_meta,
        "stage_labels": STAGE_LABELS,
        "priority_labels": PRIORITY_LABELS,
        "cum_received_hist": cum_received_hist,
        "ship_events": all_ship_events,
        "dock": {"key": "finished_wh", "row": dock_fin[0], "col": dock_fin[1]},
        "n_orders_target": n_orders,
        "note": "production/warehouse_ready 阶段耗时基于 FIFO(含优先级插队)占位近似,"
                "不是对物理单品的逐件追踪;生产阶段物料跨五栋楼流转,暂不定位到单一建筑。"
                "优先级规则是演示用的简化版(每" + str(priority_every) + "张订单给一张加急),"
                "不代表真实业务里的优先级来源。",
    }
    return result, orders_payload


def build_html(data, orders_payload, out_path, gap=28):
    THEMES = {"raw_wh": "rack", "stamp_inject": "machine", "assembly": "bench",
              "inspect_pack": "inspect", "finished_wh": "pallet"}

    def read(name):
        with open(os.path.join(VIZ_DIR, name), encoding="utf-8") as f:
            return f.read()
    template = read("campus_flat_template.html")

    buildings_payload = {k: {"theme": THEMES[k], "data": data[k]} for k in BUILD_ORDER}
    office_payload = {"title": "总部办公楼"}
    payload = {"__order__": BUILD_ORDER, "__buildings__": buildings_payload, "__gap__": gap,
               "__office__": office_payload, "__orders__": orders_payload}

    btn_html = "".join(f'<button data-k="{k}">{data[k]["title"]}</button>' for k in BUILD_ORDER)
    btn_html = f'<button data-k="__office__">{office_payload["title"]}</button>' + btn_html

    parts = {
        "/*__THREE__*/": read("three.min.js").replace("</script", "<\\/script"),
        "/*__APP__*/": read("campus_flat_app.js"),
        "__DATA__": json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"),
        "__BLDG_BUTTONS__": btn_html,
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
    ap = argparse.ArgumentParser(description="导出带优先级插队/排队可视化/质检专属标记的订单 3D 页面")
    ap.add_argument("--ticks", type=int, default=6000)
    ap.add_argument("--orders", type=int, default=6)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--gap", type=float, default=28)
    ap.add_argument("--priority-every", type=int, default=3)
    ap.add_argument("--out", default=os.path.join(ROOT, "output", "campus_3d_orders_priority.html"))
    args = ap.parse_args(argv)

    data, orders_payload = export_campus_3d_orders_priority(
        n_ticks=args.ticks, n_orders=args.orders, seed=args.seed, priority_every=args.priority_every)
    for k in BUILD_ORDER:
        s = data[k]["summary"]
        print(f"[{data[k]['title']}] {len(data[k]['ids'])} 台机器人, {data[k]['n']} 步, "
              f"完成任务 {s['tasks_completed']}, 抛锚 {s['stranded_events']}, 救援 {s['rescues']}")
    for o in orders_payload["orders"]:
        label = orders_payload["priority_labels"][o["priority"]]
        print(f"{o['id']}({label}): 数量{o['qty']}  已发货{o['shipped_qty']}/{o['qty']}  阶段轨迹={o['stage_events']}")
    size = build_html(data, orders_payload, args.out, gap=args.gap)
    print(f"已生成 {os.path.abspath(args.out)} ({size / 1024:.0f} KB),双击用 Chrome / Edge 打开。")


if __name__ == "__main__":
    main()
