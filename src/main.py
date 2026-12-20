# -*- coding: utf-8 -*-
"""
主入口:三层仓库仿真,包含两个场景。

用法(在 src 目录下):
    python main.py            # 默认:标准场景(与此前一致)
    python main.py stranded   # 抛锚演示场景:高耗电,画面里能看到抛锚、堵路、救援
    python main.py all        # 两个都跑
    python export_3d.py       # 按当前参数重新生成 3D 页面 output/warehouse_3d.html

楼层: 1F 原材料仓  2F 半成品仓  3F 成品仓;两台货梯(货梯A/货梯B)服务全部三层。

集成的能力:
    - N 层楼共享机器人池 + 全局就近调度 + 跨层乘梯(货梯口有排队位)
    - 跨层再平衡策略(需求趋势 + 积压紧急度 + 趋势预测)
    - 电量管理:每层 4 个充电位;调度按任务预估耗电挑机器人;电量最低的先充;
      电量归零就抛锚,占着格子,等救援拖去充电位
    - 多机器人碰撞/避让(窄通道排队、迎面不穿模、堵塞时绕行/让路/侧身错开)
    - 货架高度差异、真实订单数据接入、空闲机器人不占出入库站

输出(output/ 目录):
    floor{N}_layout.png          各楼层静态布局图
    building_sim.gif             标准场景动画         summary.json                标准场景统计
    stranded_demo.gif            抛锚演示动画         summary_stranded_demo.json  抛锚演示统计
"""
import os
import sys
import json

from warehouse import build_default_floor
from lift import Lift, LiftGroup
from simulation import Building, TaskGenerator, WarehouseBuildingSimulation
from orders import CsvOrderSource
from visualize import draw_floor_layout, animate_building_simulation


def build_building(floor_ids=(1, 2, 3)):
    """三层楼 + 两台货梯(单程 5 步、容量 2)。"""
    floors = {fid: build_default_floor(f"floor{fid}", kind=str(fid)) for fid in floor_ids}
    lifts = [Lift(lift_id=name, floor_ids=list(floor_ids), travel_ticks=5, capacity=2)
             for name in ("货梯A", "货梯B")]
    return Building(floors=floors, lift_group=LiftGroup(lifts)), floors


def _common_summary(sim):
    summary = sim.summary()
    summary["rebalance_relocations_log"] = [
        {"tick": t, "robot_id": rid, "from_floor": f, "to_floor": d}
        for (t, rid, f, d) in sim.rebalancer.relocations]
    summary["charge_trips_log"] = [
        {"tick": t, "robot_id": rid, "floor": fid}
        for (t, rid, fid) in sim.battery_manager.charge_trips]
    summary["strand_events_log"] = [
        {"tick": t, "robot_id": rid, "floor": fid, "task_id": tid, "requeued": rq}
        for (t, rid, fid, tid, rq) in sim.strand_events]
    summary["rescues_log"] = [
        {"tick": t, "robot_id": rid, "floor": fid} for (t, rid, fid) in sim.rescues]
    summary["failed_tasks_after_strand"] = [
        {"task_id": t.task_id, "type": t.task_type} for t in sim.failed_log]
    return summary


MAIN_TICKS = 400
STRANDED_TICKS = 480


def make_main_sim(data_dir):
    """
    标准场景的仿真对象(还没运行):默认耗电,叠加真实订单 CSV。
    返回 (sim, floors)。统计、动画、3D 导出都用它,保证参数只写在这一处。
    """
    building, floors = build_building()
    sim = WarehouseBuildingSimulation(
        building, floor_robot_counts={1: 2, 2: 3, 3: 3}, seed=7,
        rebalance_min_robots_per_floor=1, rebalance_check_interval=20,
        rebalance_cooldown_ticks=40, rebalance_imbalance_margin=0.15,
        rebalance_urgency_weight=0.5, rebalance_trend_weight=1.0, rebalance_history_len=5,
        rebalance_min_battery=35.0,
        inbound_rate_by_floor={1: 0.02, 2: 0.015, 3: 0.01},
        outbound_rate_by_floor={1: 0.005, 2: 0.02, 3: 0.05},
        transfer_rate=0.02, transfer_back_rate=0.005,
        # min_battery_to_work 必须 >= low_battery_threshold,否则调度器会抢在电量管理器
        # 之前把刚空闲的低电量机器人派去干新任务。
        low_battery_threshold=25.0, battery_check_interval=5, min_battery_to_work=25.0,
    )
    # 真实订单接入:借用一个"到达率为 0"的 TaskGenerator 来建任务,订单时间/类型/数量来自 CSV。
    builder = TaskGenerator(building, rng=sim.rng, inbound_rate=0, outbound_rate=0,
                            transfer_rate=0, transfer_back_rate=0)
    orders_csv = os.path.join(data_dir, "sample_orders.csv")
    if os.path.exists(orders_csv):
        sim.extra_task_source = CsvOrderSource(building, builder, orders_csv)
    return sim, floors


def run_main_scenario(output_dir, data_dir):
    """标准场景:默认耗电,叠加真实订单 CSV,400 步。"""
    sim, floors = make_main_sim(data_dir)
    for fid in floors:
        draw_floor_layout(floors[fid], f"{fid}F 布局图", os.path.join(output_dir, f"floor{fid}_layout.png"))
    sim.run(n_ticks=MAIN_TICKS)
    animate_building_simulation(sim, os.path.join(output_dir, "building_sim.gif"),
                                every_n_tick=2, fps=10, max_frames=150)
    summary = _common_summary(sim)
    if sim.extra_task_source is not None:
        summary["orders_csv_loaded"] = sim.extra_task_source.total_orders
    with open(os.path.join(output_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    return summary


def make_stranded_sim():
    """抛锚演示场景的仿真对象(还没运行):种子 16,每格耗电 0.9。返回 (sim, floors)。"""
    building, floors = build_building()
    sim = WarehouseBuildingSimulation(
        building, floor_robot_counts={1: 3, 2: 4, 3: 4}, seed=16, rescue_ticks=40,
        rebalance_check_interval=20, rebalance_min_battery=35.0,
        low_battery_threshold=25.0, battery_check_interval=5, min_battery_to_work=25.0,
        inbound_rate_by_floor={1: 0.06, 2: 0.05, 3: 0.03},
        outbound_rate_by_floor={1: 0.02, 2: 0.06, 3: 0.12},
        transfer_rate=0.06, transfer_back_rate=0.02,
        robot_kwargs={"drain_per_walk_cell": 0.9},
    )
    return sim, floors


def run_stranded_demo(output_dir):
    """
    抛锚演示场景(种子 16,480 步):把每格耗电调到 0.9(约默认 0.35 的 2.6 倍),
    并适当加大任务量,让机器人在作业途中耗尽电量。动画从第 170 步开始,涵盖:
      - 第 199 步起 2F/3F 陆续有机器人抛锚(画面里是红色 X,标签带 "!"),
        占着格子,别的机器人要绕行;
      - 抛锚满 40 步后被救援拖去充电位,充完自己走出凹槽;
      - 第 387~395 步 3F 入库站被两台抛锚机器人先后堵死,直到第 427~435 步救援到位;
      - 其中一次抛锚时机器人已经取了货(任务失败),另一次还没取货(任务重新排队)。
    该场景是为了演示机制而特意调高耗电,不代表默认参数下的表现(默认耗电几乎不会抛锚)。
    """
    sim, _floors = make_stranded_sim()
    sim.run(n_ticks=STRANDED_TICKS)
    animate_building_simulation(sim, os.path.join(output_dir, "stranded_demo.gif"),
                                every_n_tick=3, fps=8, max_frames=110, start_tick=170)
    summary = _common_summary(sim)
    summary["demo_note"] = "演示用高耗电场景(每格 0.9),不代表默认参数下的表现"
    with open(os.path.join(output_dir, "summary_stranded_demo.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    return summary


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    which = argv[0] if argv else "main"
    base_dir = os.path.dirname(os.path.abspath(__file__))
    output_dir = os.path.join(base_dir, "..", "output")
    data_dir = os.path.join(base_dir, "..", "data")
    os.makedirs(output_dir, exist_ok=True)

    if which in ("main", "all"):
        s = run_main_scenario(output_dir, data_dir)
        print("[标准场景]", json.dumps({k: s[k] for k in (
            "tasks_completed", "pending_at_end", "total_lift_rides", "total_charge_trips",
            "stranded_events", "rescues")}, ensure_ascii=False))
    if which in ("stranded", "all"):
        s = run_stranded_demo(output_dir)
        print("[抛锚演示]", json.dumps({k: s[k] for k in (
            "tasks_completed", "stranded_events", "rescues", "tasks_requeued_after_strand",
            "tasks_failed_after_strand", "stranded_robot_ticks")}, ensure_ascii=False))
    if which not in ("main", "stranded", "all"):
        print("用法: python main.py [main|stranded|all]")


if __name__ == "__main__":
    main()
