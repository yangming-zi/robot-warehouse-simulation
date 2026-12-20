# -*- coding: utf-8 -*-
"""
把仿真结果导出成单文件 3D 页面 output/warehouse_3d.html。

用法(在 src 目录下):
    python export_3d.py                 # 按当前参数重新跑两个场景并生成页面
    python export_3d.py --out 路径.html  # 指定输出位置

流程:
    1. 用 main.py 里的 make_main_sim / make_stranded_sim 建仿真(参数只在 main.py 里改一处);
    2. 逐步运行,每一步记录每台机器人的楼层/格子/状态/电量/携货标志,以及每台货梯的位置、
       目标、剩余步数和乘客;同时整理出抛锚/救援/再平衡/去充电事件;
    3. 把数据 + 页面脚本 + three.js 拼成一个 HTML,不依赖网络。

注意:改了 main.py 里的参数后,要重新运行本脚本,3D 页面才会跟着变
(python main.py 只会更新统计和 GIF)。
"""
import os
import sys
import json
import itertools
import argparse

import simulation
from main import make_main_sim, make_stranded_sim, MAIN_TICKS, STRANDED_TICKS

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
VIZ_DIR = os.path.join(ROOT, "viz3d")
DATA_DIR = os.path.join(ROOT, "data")

# 与页面脚本里的 STATES 顺序一致,不要随意调换
STATES = ["空闲", "行走中", "抓取中", "放置中", "等待货梯", "乘梯中", "充电中", "抛锚"]
STATE_INDEX = {name: i for i, name in enumerate(STATES)}
SUMMARY_KEYS = ["tasks_completed", "pending_at_end", "total_lift_rides", "total_charge_trips",
                "stranded_events", "rescues", "tasks_failed_after_strand", "tasks_requeued_after_strand"]


def export_scenario(factory, n_ticks, title, desc):
    """运行一个场景并返回页面需要的数据字典。"""
    simulation._task_id_counter = itertools.count(1)   # 每个场景的任务编号都从 1 开始
    sim, floors = factory()
    ids = [r.robot_id for r in sim.robots]
    if len(ids) > 31:
        raise SystemExit(f"机器人有 {len(ids)} 台,超过 3D 页面支持的 31 台(乘梯用位掩码记录)。")
    index = {rid: i for i, rid in enumerate(ids)}

    frames, lifts, meta = [], [], []
    for _ in range(n_ticks):
        sim.step()
        row = []
        for r in sim.robots:
            flags = (1 if r.carrying else 0) | (2 if r.is_relocating else 0) | (4 if r.is_charging_trip else 0)
            row += [r.floor_id, r.pos[0], r.pos[1], STATE_INDEX[r.state.value], flags, int(round(r.battery_pct))]
        frames.append(row)
        lrow = []
        for lf in sim.building.lift_group.lifts:
            mask = 0
            for rider in lf.riders:
                mask |= 1 << index[rider.robot_id]
            lrow += [lf.current_floor, lf.target_floor or 0, lf.timer, mask]
        lifts.append(lrow)
        meta.append([len(sim.completed_log), len(sim.pending_tasks)])

    events = []
    for (t, rid, fid, tid, requeued) in sim.strand_events:
        if tid is None:
            extra = ""
        elif requeued:
            extra = f",任务#{tid}还没取货,重新排队"
        else:
            extra = f",已取货的任务#{tid}失败"
        events.append(dict(t=t - 1, type="strand", robot=index[rid], floor=fid,
                           text=f"{rid} 在 {fid}F 电量耗尽抛锚{extra}"))
    for (t, rid, fid) in sim.rescues:
        events.append(dict(t=t - 1, type="rescue", robot=index[rid], floor=fid,
                           text=f"{rid} 被救援,拖到 {fid}F 充电位充电"))
    for (t, rid, src, dst) in sim.rebalancer.relocations:
        events.append(dict(t=t - 1, type="reloc", robot=index[rid], floor=src,
                           text=f"{rid} 从 {src}F 调往 {dst}F(再平衡)"))
    for (t, rid, fid) in sim.battery_manager.charge_trips:
        events.append(dict(t=t - 1, type="charge", robot=index[rid], floor=fid,
                           text=f"{rid} 电量低,前往 {fid}F 充电位"))
    events.sort(key=lambda e: e["t"])

    summary = sim.summary()
    return dict(
        title=title, desc=desc, ids=ids, n=n_ticks, frames=frames, lifts=lifts, meta=meta,
        events=events, travel=sim.building.lift_group.travel_ticks,
        grids={str(fid): ["".join(row) for row in floors[fid].grid] for fid in floors},
        summary={k: summary[k] for k in SUMMARY_KEYS},
    )


def build_html(data, out_path):
    """把数据、脚本、three.js 拼进模板,写成单文件 HTML。"""
    def read(name):
        with open(os.path.join(VIZ_DIR, name), encoding="utf-8") as f:
            return f.read()
    template = read("scene_template.html")
    parts = {
        "/*__THREE__*/": read("three.min.js").replace("</script", "<\\/script"),
        "/*__APP__*/": read("scene_app.js"),
        "__DATA__": json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"),
    }
    # 一次扫描完成替换,避免把已经插入的内容再当作占位符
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
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:   # 固定 LF,各平台输出一致
        f.write(html)
    return len(html)


def main(argv=None):
    ap = argparse.ArgumentParser(description="按当前仿真参数重新生成 3D 页面")
    ap.add_argument("--out", default=os.path.join(ROOT, "output", "warehouse_3d.html"))
    args = ap.parse_args(argv)

    scenarios = {
        "main": export_scenario(
            lambda: make_main_sim(DATA_DIR), MAIN_TICKS, "标准场景",
            f"默认耗电,叠加真实订单 CSV。机器人在 3 层楼之间作业,{MAIN_TICKS} 步内几乎不会抛锚。"),
        "stranded": export_scenario(
            make_stranded_sim, STRANDED_TICKS, "抛锚演示",
            f"耗电调到默认的 2.6 倍的演示场景:中途会耗尽电量抛锚,占着格子,等救援拖去充电。"),
    }
    if scenarios["main"]["grids"] != scenarios["stranded"]["grids"]:
        raise SystemExit("两个场景的楼层布局不一致,3D 页面只支持同一套布局。")
    for key, label in (("main", "标准场景"), ("stranded", "抛锚演示")):
        s = scenarios[key]
        print(f"[{label}] {len(s['ids'])} 台机器人, {s['n']} 步, 事件 {len(s['events'])} 条, "
              f"完成任务 {s['summary']['tasks_completed']}, 抛锚 {s['summary']['stranded_events']}, "
              f"救援 {s['summary']['rescues']}")
    size = build_html(scenarios, args.out)
    print(f"已生成 {os.path.abspath(args.out)} ({size / 1024:.0f} KB),双击用 Chrome / Edge 打开。")


if __name__ == "__main__":
    main()
