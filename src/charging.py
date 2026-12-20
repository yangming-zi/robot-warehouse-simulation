# -*- coding: utf-8 -*-
"""
充电策略变体(可选,默认不启用;不修改 simulation.py)。

背景(见 output/benchmark_baseline.md):
  - 所有机器人同时从 100% 起步、耗电速度相近,所以会在差不多的时刻跌到 25% 的充电阈值,
    充电出行扎堆(25 步窗口内平均 3.6 次,标准场景最多 6 次;每层只有 4 个充电位)。
  - 原策略只在"空闲且电量 < 25%"时才去充电,而利用率约 84%,机器人很少空闲,
    于是很多台一路干到电量见底(标准场景全程最低电量均值 10.8%,高耗电场景平均抛锚 2.9 次)。

OpportunisticBatteryManager:在原有规则之外加一条"机会充电"——
  机器人刚好没活干(调度器本拍没给它派任务)、电量低于 opp_threshold、本层有足够多的空闲充电位时,
  顺手去充一下。这样充电被分散到各自的空闲间隙里,而不是都等到 25% 才一起去抢。
  关键保护:
    - reserve_slots:至少给"真正低电量"的机器人留几个充电位,机会充电不能把它们挤掉;
    - 机会充电只发生在机器人空闲时,不会打断正在做的任务。

用法:
    from charging import install_opportunistic
    sim, _ = make_main_sim(data_dir)
    install_opportunistic(sim, opp_threshold=60.0, reserve_slots=1)
"""
from simulation import BatteryManager
from robot import RobotState


class OpportunisticBatteryManager(BatteryManager):
    def __init__(self, building, low_battery_threshold=25.0, check_interval=5,
                 opp_threshold=60.0, reserve_slots=1):
        super().__init__(building, low_battery_threshold=low_battery_threshold,
                         check_interval=check_interval)
        self.opp_threshold = opp_threshold
        self.reserve_slots = reserve_slots
        self.opp_trips = []          # [(tick, robot_id, floor_id)] 机会充电出行

    def maybe_send_to_charge(self, tick, robots, top_up=False, top_up_threshold=45.0):
        # 1) 原有规则:低于阈值(或积压时低于 top_up 阈值)的空闲机器人,电量最低的先拿充电位
        super().maybe_send_to_charge(tick, robots, top_up=top_up, top_up_threshold=top_up_threshold)
        if tick % self.check_interval != 0:
            return
        # 2) 机会充电:仍然空闲(没被派活、也没被上一步送去充电)的机器人
        cands = [r for r in robots
                 if r.state == RobotState.IDLE and r.battery < self.opp_threshold]
        cands.sort(key=lambda r: r.battery)
        for r in cands:
            fl = self.building.floors[r.floor_id]
            free = len(fl.charge_slots) - len(fl.charge_taken)
            critical = r.battery < self.low_battery_threshold   # 已经低于阈值的不受预留限制
            if not critical and free <= self.reserve_slots:
                continue
            if r.go_charge():
                self.opp_trips.append((tick, r.robot_id, r.floor_id))
                self.charge_trips.append((tick, r.robot_id, r.floor_id))


def install_opportunistic(sim, opp_threshold=60.0, reserve_slots=1):
    """把仿真对象里的电量管理器换成机会充电版本(沿用原来的阈值与检查周期)。"""
    old = sim.battery_manager
    sim.battery_manager = OpportunisticBatteryManager(
        sim.building, low_battery_threshold=old.low_battery_threshold,
        check_interval=old.check_interval,
        opp_threshold=opp_threshold, reserve_slots=reserve_slots)
    return sim
