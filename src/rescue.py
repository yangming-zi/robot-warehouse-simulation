# -*- coding: utf-8 -*-
"""
缓解"去充电途中抛锚"(不修改 simulation.py / robot.py / warehouse.py)。

背景(详见 output/充电策略实验记录.md):高耗电场景 40 个种子共 115 次抛锚,
57% 发生在"去充电的路上"——机器人出发时电量中位只有 18%,到最近充电位的曼哈顿
距离中位 11 格,行程中位 25.5 步,途中还可能被挡(最多 50 步)。换算下来 18% 电量
(每格耗电 0.9 时约够走 20 格)和"11 格曼哈顿距离 + 绕路"几乎是贴着走,稍微绕远
一点或被多挡几步就可能耗尽。

已经验证过的两条路不通(见充电策略实验记录):
  - 统一抬高充电触发阈值 / 统一按格数放大调度预留电量:对所有机器人一视同仁地
    更保守,标准场景因此损失吞吐,高耗电场景也没换来明显收益。

本模块试的是"按距离而不是按统一阈值"的思路:只让**当前确实离充电位远**的机器人
提前出发,离得近的机器人仍按原规则,不被殃及。

`DistanceAwareBatteryManager`:每个检查周期,先算每个空闲机器人到本层最近充电位
的真实 BFS 步数(不是曼哈顿距离),如果"现在的电量 - 这段路的预估耗电(含安全系数)"
已经不够,就算还没跌破静态阈值也立刻出发;离得近、电量充足的机器人不受影响,
仍然走原来的 `BatteryManager` 逻辑。
"""
from simulation import BatteryManager
from robot import RobotState


class DistanceAwareBatteryManager(BatteryManager):
    def __init__(self, building, low_battery_threshold=25.0, check_interval=5,
                 safety=1.3, margin=3.0):
        super().__init__(building, low_battery_threshold=low_battery_threshold,
                         check_interval=check_interval)
        self.safety = safety
        self.margin = margin
        self.distance_triggered = []   # [(tick, robot_id, floor_id, real_dist)]

    def _nearest_charge_dist(self, floor, pos):
        best = None
        for slot in floor.charge_slots:
            path = floor.bfs_path(pos, slot)
            if path:
                d = len(path) - 1
                best = d if best is None else min(best, d)
        return best

    def maybe_send_to_charge(self, tick, robots, top_up=False, top_up_threshold=45.0):
        if tick % self.check_interval == 0:
            for r in robots:
                if r.state != RobotState.IDLE:
                    continue
                if r.battery < self.low_battery_threshold:
                    continue   # 已经低于静态阈值,交给下面原有逻辑按电量排序处理
                fl = self.building.floors[r.floor_id]
                dist = self._nearest_charge_dist(fl, r.pos)
                if dist is None:
                    continue
                needed = dist * r.drain_per_walk_cell * self.safety + self.margin
                if r.battery - needed <= 0:
                    if r.go_charge():
                        self.charge_trips.append((tick, r.robot_id, r.floor_id))
                        self.distance_triggered.append((tick, r.robot_id, r.floor_id, dist))
        super().maybe_send_to_charge(tick, robots, top_up=top_up, top_up_threshold=top_up_threshold)


def install_distance_aware(sim, safety=1.3, margin=3.0):
    old = sim.battery_manager
    sim.battery_manager = DistanceAwareBatteryManager(
        sim.building, low_battery_threshold=old.low_battery_threshold,
        check_interval=old.check_interval, safety=safety, margin=margin)
    return sim
