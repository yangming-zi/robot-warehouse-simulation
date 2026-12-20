# -*- coding: utf-8 -*-
"""
建筑(Building)与多楼层仿真模块
==================================
Building 把任意数量的楼层(Floor)和一个货梯组(LiftGroup)组合成一个整体,
并负责把任务翻译成机器人可执行的"计划"(行走/动作/乘梯/充电步骤序列)。

TaskGenerator 既生成同层任务(入库上架、出库分拣),也生成跨层任务
(inter_floor_transfer)。当楼层数 >= 2 时,跨层转运默认沿楼层编号顺序
"链式"发生(1->2, 2->3, ...,代表原材料逐级加工为成品),同时保留少量
反向转运(退货/多余物料送回上一级)。

Scheduler 面向"所有楼层共享的机器人池"做调度,并跳过电量过低、
不适合再接新任务的机器人。

BatteryManager 周期性检查空闲机器人的电量,低于阈值就派去本层充电站。

Rebalancer 按需求趋势 vs 运力结构,在楼层间动态调配机器人(任意楼层数通用)。

resolve_collisions 在每个仿真步机器人真正移动之前,对同一楼层内所有
"行走中"机器人想要进入的下一格做一次全局冲突消解,实现简单的避让/排队。

WarehouseBuildingSimulation 是整体仿真循环:每个 tick 生成任务 -> 调度
-> 跨层再平衡 -> 电量管理 -> 碰撞消解 -> 机器人推进一步 -> 货梯组推进一步
-> 记录快照(供可视化使用)。
"""
import random
import itertools
from collections import deque

from robot import HumanoidRobot, RobotState


_task_id_counter = itertools.count(1)


def manhattan(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


class Task:
    """
    一个仓库作业任务,支持同层或跨层。

    task_type: "inbound_putaway" / "outbound_pick" / "inter_floor_transfer"
    pickup_floor / drop_floor: 取货/放货所在楼层编号。相等则为同层任务。
    pickup_cell / drop_cell: 对应楼层上机器人需要站立的通行格坐标。
    pickup_fn(qty) -> list[sku]: 执行取货动作时调用。
    drop_fn(items): 执行放货动作时调用。
    pickup_level / drop_level: 取货/放货货架的高度层级(0/1/2),
                                用于计算实际抓取/放置耗时。
    """

    def __init__(self, task_type, pickup_floor, pickup_cell, drop_floor, drop_cell,
                 pickup_fn, drop_fn, qty=1, sku="SKU", created_tick=0,
                 pickup_level=1, drop_level=1):
        self.task_id = next(_task_id_counter)
        self.task_type = task_type
        self.pickup_floor = pickup_floor
        self.pickup_cell = pickup_cell
        self.drop_floor = drop_floor
        self.drop_cell = drop_cell
        self.pickup_fn = pickup_fn
        self.drop_fn = drop_fn
        self.qty = qty
        self.sku = sku
        self.created_tick = created_tick
        self.done_tick = None
        self.pickup_level = pickup_level
        self.drop_level = drop_level

    @property
    def is_cross_floor(self):
        return self.pickup_floor != self.drop_floor

    def __repr__(self):
        return (f"Task(#{self.task_id} {self.task_type} {self.sku}x{self.qty} "
                f"{self.pickup_floor}F->{self.drop_floor}F)")


class Building:
    """把若干楼层 + 一个货梯组组合成一个整体,并提供"任务 -> 机器人计划"的翻译。"""

    def __init__(self, floors: dict, lift_group):
        self.floors = floors  # {floor_id: Floor}
        self.lift_group = lift_group
        for lift in lift_group.lifts:
            lift.floors = floors  # 让货梯能释放排队位、把乘客挪到货梯口

    # 向后兼容:旧代码/文档中把货梯统称为 building.lift,这里保留同一对象的别名。
    @property
    def lift(self):
        return self.lift_group

    def build_plan(self, robot, task):
        """
        把一个任务翻译成机器人要依次执行的步骤列表(行走/动作/乘梯)。
        若任何一段路径不可达,返回 None(调用方应将任务留在待分配队列)。
        """
        steps = []

        if robot.floor_id != task.pickup_floor:
            door_here = self.floors[robot.floor_id].stations["lift"]
            if self.floors[robot.floor_id].bfs_path(robot.pos, door_here) is None:
                return None
            steps.append({"type": "walk_lobby"})
            steps.append({"type": "lift", "dest_floor": task.pickup_floor})

            lift_port_there = self.floors[task.pickup_floor].stations["lift"]
            path_to_pickup = self.floors[task.pickup_floor].bfs_path(lift_port_there, task.pickup_cell)
            if path_to_pickup is None:
                return None
            steps.append({"type": "walk", "path": path_to_pickup})
        else:
            path_to_pickup = self.floors[robot.floor_id].bfs_path(robot.pos, task.pickup_cell)
            if path_to_pickup is None:
                return None
            steps.append({"type": "walk", "path": path_to_pickup})

        grasp_ticks = HumanoidRobot.action_ticks_for_level(robot.grasp_ticks, task.pickup_level)
        steps.append({"type": "action", "name": "grasp", "ticks": grasp_ticks, "fn": task.pickup_fn})

        if task.pickup_floor != task.drop_floor:
            door_pickup = self.floors[task.pickup_floor].stations["lift"]
            if self.floors[task.pickup_floor].bfs_path(task.pickup_cell, door_pickup) is None:
                return None
            steps.append({"type": "walk_lobby"})
            steps.append({"type": "lift", "dest_floor": task.drop_floor})

            lift_port_drop_floor = self.floors[task.drop_floor].stations["lift"]
            path_to_drop = self.floors[task.drop_floor].bfs_path(lift_port_drop_floor, task.drop_cell)
            if path_to_drop is None:
                return None
            steps.append({"type": "walk", "path": path_to_drop})
        else:
            path_to_drop = self.floors[task.pickup_floor].bfs_path(task.pickup_cell, task.drop_cell)
            if path_to_drop is None:
                return None
            steps.append({"type": "walk", "path": path_to_drop})

        place_ticks = HumanoidRobot.action_ticks_for_level(robot.place_ticks, task.drop_level)
        steps.append({"type": "action", "name": "place", "ticks": place_ticks, "fn": task.drop_fn})
        return steps

    def build_relocation_plan(self, robot, dest_floor_id):
        """
        构建一个"跨层再平衡"计划:只包含走到本层货梯口 -> 乘梯 -> 到达后走到
        待命点,不包含任何抓取/放置动作(不对应具体货物)。
        """
        if robot.floor_id == dest_floor_id:
            return None
        door_here = self.floors[robot.floor_id].stations["lift"]
        if self.floors[robot.floor_id].bfs_path(robot.pos, door_here) is None:
            return None
        steps = [{"type": "walk_lobby"}, {"type": "lift", "dest_floor": dest_floor_id}]

        lift_port_there = self.floors[dest_floor_id].stations["lift"]
        idle_pos = self.floor_idle_pos(dest_floor_id)
        path_after = self.floors[dest_floor_id].bfs_path(lift_port_there, idle_pos)
        steps.append({"type": "walk", "path": path_after if path_after else [lift_port_there]})
        return steps

    def build_charge_plan(self, robot):
        """前往本层空闲充电位充电:走到充电位 -> 充到约 90% -> 走出凹槽。没有空位返回 None(稍后重试)。"""
        if not self.floors[robot.floor_id].has_free_charge_slot():
            return None
        return [{"type": "walk_charge"}, {"type": "charge"}, {"type": "walk_exit"}]

    def floor_idle_pos(self, floor_id):
        """某层机器人默认的待命点(通道中部靠入库站一侧),与初始布机位置保持一致。"""
        floor = self.floors[floor_id]
        row = floor.n_rows // 2
        pos = (row, 0)
        while not floor.is_walkable(*pos):
            pos = (pos[0] + 1, pos[1])
        return pos

    def floor_idle_positions(self, floor_id, n):
        """
        返回某层 n 个彼此不同的可通行格子,从默认待命点向外扩散——
        用于初始布置多台机器人时让它们不完全重叠在同一个点上
        (纯粹为了可视化效果更自然,不影响调度/寻路逻辑本身)。
        """
        floor = self.floors[floor_id]
        rally = self.floor_idle_pos(floor_id)
        positions = [rally]
        row, col = rally
        offset = 1
        while len(positions) < n:
            for cand in [(row, col + offset), (row - 1, col + offset), (row + 1, col + offset)]:
                if floor.is_walkable(*cand) and cand not in positions:
                    positions.append(cand)
                    if len(positions) >= n:
                        break
            offset += 1
            if offset > floor.n_cols:
                break  # 安全阀,避免极端情况下死循环
        while len(positions) < n:
            positions.append(rally)  # 实在凑不够就允许少量重叠
        return positions

    def estimate_task_energy(self, robot, task, safety=1.5):
        """
        粗估机器人完成该任务(含去取货点的路程)要消耗的电量。
        用曼哈顿距离估行走格数(实际要绕货架,所以乘安全系数),再加一点动作能耗,
        以及做完后走回放货楼层充电位所需的电量。
        """
        cells = self.estimate_cost(robot, task)
        if task.pickup_floor == task.drop_floor:
            cells += manhattan(task.pickup_cell, task.drop_cell)
        else:
            lp = self.floors[task.pickup_floor].stations["lift"]
            ld = self.floors[task.drop_floor].stations["lift"]
            cells += manhattan(task.pickup_cell, lp) + manhattan(ld, task.drop_cell)
        # 做完这一单后还要能走到放货楼层的充电位,否则会在路上耗尽(曾观测到接完单只剩 4% 电量、
        # 离充电位 20+ 格的情况)。这段回程耗电一并算进去。
        drop_floor = self.floors[task.drop_floor]
        back = min((manhattan(task.drop_cell, c) for c in drop_floor.charge_slots), default=0)
        return (cells + back) * robot.drain_per_walk_cell * safety + 1.0

    def estimate_cost(self, robot, task):
        """估算机器人完成该任务"取货前"所需的步数,用于调度器挑选最近的机器人。"""
        if robot.floor_id == task.pickup_floor:
            return manhattan(robot.pos, task.pickup_cell)
        lift_port_here = self.floors[robot.floor_id].stations["lift"]
        lift_port_pickup = self.floors[task.pickup_floor].stations["lift"]
        return (manhattan(robot.pos, lift_port_here)
                + self.lift_group.travel_ticks
                + manhattan(lift_port_pickup, task.pickup_cell))


class TaskGenerator:
    """
    按设定的到达率随机生成同层任务与跨层转运任务,支持任意数量楼层。

    inbound_rate / outbound_rate: 所有楼层的默认到达概率。
    inbound_rate_by_floor / outbound_rate_by_floor: 可选的 {floor_id: rate}
    覆盖字典,用于模拟某层需求明显偏高/偏低的场景。
    transfer_rate: 相邻楼层之间(按楼层编号从小到大,代表原材料逐级加工/
                   流转)发生跨层转运的到达概率。
    transfer_back_rate: 反向(从大编号楼层送回小编号楼层,代表退货/多余
                         物料送回上一级)的到达概率,通常明显低于正向。
    """

    def __init__(self, building, rng=None, inbound_rate=0.12, outbound_rate=0.12,
                 transfer_rate=0.05, transfer_back_rate=0.02,
                 inbound_rate_by_floor=None, outbound_rate_by_floor=None):
        self.building = building
        self.rng = rng or random.Random()
        self.inbound_rate = inbound_rate
        self.outbound_rate = outbound_rate
        self.transfer_rate = transfer_rate
        self.transfer_back_rate = transfer_back_rate
        self.inbound_rate_by_floor = inbound_rate_by_floor or {}
        self.outbound_rate_by_floor = outbound_rate_by_floor or {}
        self.sku_counter = itertools.count(1)
        self.floor_ids_sorted = sorted(building.floors.keys())

    def _floor_kind(self, floor_id):
        idx = self.floor_ids_sorted.index(floor_id) if floor_id in self.floor_ids_sorted else 0
        if idx == 0:
            return "raw"
        if idx == len(self.floor_ids_sorted) - 1:
            return "finished"
        return "wip"

    def maybe_generate(self, tick):
        tasks = []
        for floor_id, floor in self.building.floors.items():
            kind = self._floor_kind(floor_id)
            in_rate = self.inbound_rate_by_floor.get(floor_id, self.inbound_rate)
            out_rate = self.outbound_rate_by_floor.get(floor_id, self.outbound_rate)
            if self.rng.random() < in_rate:
                t = self._make_inbound_task(floor_id, floor, kind, tick)
                if t:
                    tasks.append(t)
            if self.rng.random() < out_rate:
                t = self._make_outbound_task(floor_id, floor, kind, tick)
                if t:
                    tasks.append(t)

        # 链式跨层转运:编号相邻的楼层之间,默认沿编号从小到大的方向流转
        # (原材料 -> 半成品 -> 成品 ...),同时保留少量反向转运。
        for a, b in zip(self.floor_ids_sorted, self.floor_ids_sorted[1:]):
            if self.rng.random() < self.transfer_rate:
                t = self._make_transfer_task(a, b, tick)
                if t:
                    tasks.append(t)
            if self.rng.random() < self.transfer_back_rate:
                t = self._make_transfer_task(b, a, tick)
                if t:
                    tasks.append(t)
        return tasks

    def _make_inbound_task(self, floor_id, floor, kind, tick, sku=None, qty=None):
        loc = floor.random_empty_location(self.rng)
        if loc is None:
            return None
        drop_cells = floor.neighbors_of_shelf(loc.row, loc.col)
        if not drop_cells:
            return None
        drop_cell = self.rng.choice(drop_cells)
        pickup_cell = floor.stations["inbound"]
        sku = sku or f"{kind}-SKU-{next(self.sku_counter):04d}"
        qty = qty if qty is not None else self.rng.randint(1, 3)

        def pickup_fn(q, sku=sku):
            return [sku] * q

        def drop_fn(items, loc=loc):
            loc.put(items[0] if items else "SKU", qty=len(items))

        return Task("inbound_putaway", floor_id, pickup_cell, floor_id, drop_cell,
                     pickup_fn, drop_fn, qty=qty, sku=sku, created_tick=tick,
                     pickup_level=1, drop_level=loc.level)

    def _make_outbound_task(self, floor_id, floor, kind, tick, sku=None, qty=None):
        loc = floor.random_nonempty_location(self.rng)
        if loc is None:
            return None
        pickup_cells = floor.neighbors_of_shelf(loc.row, loc.col)
        if not pickup_cells:
            return None
        pickup_cell = self.rng.choice(pickup_cells)
        drop_cell = floor.stations["outbound"]
        qty = min(qty if qty is not None else self.rng.randint(1, 3), max(loc.occupied, 1))
        qty = min(qty, loc.occupied)
        if qty <= 0:
            return None
        sku = sku or (loc.items[-1] if loc.items else "SKU")

        def pickup_fn(q, loc=loc):
            return loc.take(q)

        def drop_fn(items):
            pass  # 到达出库站即视为完成发货

        return Task("outbound_pick", floor_id, pickup_cell, floor_id, drop_cell,
                     pickup_fn, drop_fn, qty=qty, sku=sku, created_tick=tick,
                     pickup_level=loc.level, drop_level=1)

    def _make_transfer_task(self, from_floor_id, to_floor_id, tick, qty=None):
        """跨楼层转运任务:从一层货架取货,送到另一层货架。"""
        if from_floor_id not in self.building.floors or to_floor_id not in self.building.floors:
            return None
        from_floor = self.building.floors[from_floor_id]
        to_floor = self.building.floors[to_floor_id]

        loc = from_floor.random_nonempty_location(self.rng)
        if loc is None:
            return None
        pickup_cells = from_floor.neighbors_of_shelf(loc.row, loc.col)
        if not pickup_cells:
            return None
        pickup_cell = self.rng.choice(pickup_cells)

        drop_loc = to_floor.random_empty_location(self.rng)
        if drop_loc is None:
            return None
        drop_cells = to_floor.neighbors_of_shelf(drop_loc.row, drop_loc.col)
        if not drop_cells:
            return None
        drop_cell = self.rng.choice(drop_cells)

        qty = min(qty if qty is not None else self.rng.randint(1, 2), loc.occupied)
        if qty <= 0:
            return None
        sku = loc.items[-1] if loc.items else "SKU"

        def pickup_fn(q, loc=loc):
            return loc.take(q)

        def drop_fn(items, drop_loc=drop_loc):
            drop_loc.put(items[0] if items else "SKU", qty=len(items))

        return Task("inter_floor_transfer", from_floor_id, pickup_cell, to_floor_id, drop_cell,
                     pickup_fn, drop_fn, qty=qty, sku=sku, created_tick=tick,
                     pickup_level=loc.level, drop_level=drop_loc.level)


class Scheduler:
    """
    面向所有楼层共享的机器人池的贪心调度:为每个任务挑选预估耗时最小、且
    **电量够干完这一单**的空闲机器人。

    除了"电量不低于 min_battery_to_work"这条底线,还要求
    `电量 - 预估任务耗电 >= energy_reserve`,避免机器人 26% 电量接了跨层长任务、
    走到一半耗尽。因电量不够而没人能接的任务,会把 energy_starved 置位,
    供电量管理器让"电量偏低但还没到充电阈值"的空闲机器人顺手去补电。
    """

    @staticmethod
    def assign(pending_tasks, robots, building, min_battery_to_work=20.0,
               energy_reserve=8.0, energy_starved=None):
        idle_robots = [
            r for r in robots
            if r.state == RobotState.IDLE and r.battery >= min_battery_to_work
        ]
        remaining = []
        for task in pending_tasks:
            if not idle_robots:
                remaining.append(task)
                continue
            feasible = [r for r in idle_robots
                        if r.battery - building.estimate_task_energy(r, task) >= energy_reserve]
            if not feasible:
                remaining.append(task)
                if energy_starved is not None:
                    energy_starved.append(task)
                continue
            chosen = min(feasible, key=lambda r: building.estimate_cost(r, task))
            idle_robots.remove(chosen)
            if not chosen.assign_task(task):
                remaining.append(task)
                idle_robots.append(chosen)
        return remaining


class BatteryManager:
    """
    电量管理器:周期性检查空闲机器人的电量,低于 low_battery_threshold 时
    派去本层充电站补充电量,充到 90% 左右自动恢复空闲、重新可被调度。
    """

    def __init__(self, building, low_battery_threshold=25.0, check_interval=5):
        self.building = building
        self.low_battery_threshold = low_battery_threshold
        self.check_interval = check_interval
        self.charge_trips = []  # [(tick, robot_id, floor_id), ...]
        self.denied = 0         # 想充电但本层充电位全满的次数(会在下个检查周期重试)
        self.waiting = {}       # robot_id -> 第一次被拒的 tick(正在等充电位)
        self.wait_ticks = []    # 每次最终拿到充电位时,已经等了多少步

    def maybe_send_to_charge(self, tick, robots, top_up=False, top_up_threshold=45.0):
        """
        top_up=True 表示当前有任务因"没有电量够用的机器人"而积压:这时电量偏低
        (低于 top_up_threshold)的空闲机器人也顺手去补电,否则它们既接不了活、
        又够不着充电阈值,会一直干等。
        """
        if tick % self.check_interval != 0:
            return
        limit = max(self.low_battery_threshold, top_up_threshold) if top_up else self.low_battery_threshold
        cands = [r for r in robots if r.state == RobotState.IDLE and r.battery < limit]
        cands.sort(key=lambda r: r.battery)   # 叫号规则:电量最低的先拿充电位,而不是谁在列表前面谁先
        for r in cands:
            if r.go_charge():
                self.charge_trips.append((tick, r.robot_id, r.floor_id))
                self.wait_ticks.append(tick - self.waiting.pop(r.robot_id, tick))
            else:
                self.denied += 1
                self.waiting.setdefault(r.robot_id, tick)
        # 已经不需要等了(去干别的活 / 抛锚了)的,从等待名单里清掉
        cand_ids = {r.robot_id for r in cands}
        for rid in [k for k in self.waiting if k not in cand_ids]:
            del self.waiting[rid]


class Rebalancer:
    """
    跨层再平衡策略(基于需求趋势,而非某一瞬间的积压快照),通用支持任意
    数量楼层。

    说明:由于 Scheduler 本身已经是"全局就近调度"(任一楼层的空闲机器人都可能
    被派去另一楼层响应一个任务),调度完成后不可能同时出现"某层有积压 且 另一层
    有空闲机器人"——只要还有空闲机器人,Scheduler 就已经把它用掉了。因此单纯看
    "此刻的积压 vs 此刻的空闲"永远抓不到再平衡的机会。

    真正有价值的再平衡,是在抓到这一瞬间的空档之前就动手:持续追踪两层最近一段
    时间"新增任务量"的占比(需求结构),与两层当前"驻留机器人数"的占比(运力结构)
    对比——如果某层长期占了更大的需求份额,但驻留的机器人份额明显偏低,就从
    "运力份额明显超过需求份额"的楼层,抽一台当前空闲的机器人过去支援,
    到达后就地转为空闲、留在新楼层等待调度,不强制再回到原楼层。

    本版本在"到达率需求份额"之上叠加了两个优化:

    1. **任务紧急度权重**:不只看"最近新增了多少任务",还看"待分配队列里
       已经等了多久的任务"——等待越久的任务,对该楼层需求信号的贡献越大。
    2. **趋势预测**:记录每次统计窗口得到的"需求份额"历史,计算其变化趋势
       (最近几个窗口的平均环比变化),并按 `trend_weight` 把这个趋势向前
       外推一段,提前把目标份额上调/下调。
    """

    def __init__(self, building, min_robots_per_floor=1, check_interval=20,
                 cooldown_ticks=40, imbalance_margin=0.15,
                 urgency_weight=0.5, trend_weight=0.5, history_len=5,
                 min_battery_for_relocation=35.0):
        self.building = building
        self.min_robots_per_floor = min_robots_per_floor
        self.check_interval = check_interval
        self.cooldown_ticks = cooldown_ticks
        self.imbalance_margin = imbalance_margin
        self.urgency_weight = urgency_weight
        self.trend_weight = trend_weight
        self.min_battery_for_relocation = min_battery_for_relocation
        self.demand_count = {fid: 0 for fid in building.floors}
        self.share_history = {fid: deque(maxlen=history_len) for fid in building.floors}
        self.relocations = []  # [(tick, robot_id, from_floor, to_floor), ...]

    def record_demand(self, new_tasks):
        for t in new_tasks:
            if t.pickup_floor in self.demand_count:
                self.demand_count[t.pickup_floor] += 1

    def _combined_demand_share(self, tick, floor_ids, pending_tasks):
        demand_snapshot = dict(self.demand_count)
        self.demand_count = {fid: 0 for fid in floor_ids}
        total_demand = sum(demand_snapshot.values())
        rate_share = (
            {fid: demand_snapshot.get(fid, 0) / total_demand for fid in floor_ids}
            if total_demand > 0 else None
        )

        urgency_weight_sum = {fid: 0.0 for fid in floor_ids}
        for t in pending_tasks:
            if t.pickup_floor in urgency_weight_sum:
                urgency_weight_sum[t.pickup_floor] += max(0, tick - t.created_tick)
        total_urgency = sum(urgency_weight_sum.values())
        urgency_share = (
            {fid: urgency_weight_sum[fid] / total_urgency for fid in floor_ids}
            if total_urgency > 0 else None
        )

        if rate_share is None and urgency_share is None:
            return None
        if rate_share is None:
            return urgency_share
        if urgency_share is None:
            return rate_share
        w = self.urgency_weight
        return {fid: (1 - w) * rate_share[fid] + w * urgency_share[fid] for fid in floor_ids}

    def _predicted_share(self, floor_ids, combined_share):
        for fid in floor_ids:
            self.share_history[fid].append(combined_share[fid])

        predicted = {}
        for fid in floor_ids:
            hist = list(self.share_history[fid])
            if len(hist) >= 2:
                deltas = [hist[i] - hist[i - 1] for i in range(1, len(hist))]
                trend = sum(deltas) / len(deltas)
            else:
                trend = 0.0
            predicted[fid] = combined_share[fid] + self.trend_weight * trend

        clipped = {fid: max(0.0, predicted[fid]) for fid in floor_ids}
        total = sum(clipped.values())
        if total <= 0:
            return combined_share
        return {fid: clipped[fid] / total for fid in floor_ids}

    def maybe_rebalance(self, tick, robots, pending_tasks):
        if tick % self.check_interval != 0:
            return

        floor_ids = list(self.building.floors.keys())

        combined_share = self._combined_demand_share(tick, floor_ids, pending_tasks)
        if combined_share is None:
            return

        target_share = self._predicted_share(floor_ids, combined_share)

        total_robots = len(robots)
        robots_by_floor = {fid: [] for fid in floor_ids}
        for r in robots:
            robots_by_floor.setdefault(r.floor_id, []).append(r)

        actual_share = {fid: len(robots_by_floor.get(fid, [])) / total_robots for fid in floor_ids}

        under_provisioned = sorted(
            [fid for fid in floor_ids if target_share[fid] - actual_share[fid] > self.imbalance_margin],
            key=lambda fid: -(target_share[fid] - actual_share[fid]),
        )

        for need_fid in under_provisioned:
            donor_fid = None
            donor_robot = None
            for fid in floor_ids:
                if fid == need_fid:
                    continue
                over_provisioned = actual_share[fid] - target_share[fid] > self.imbalance_margin
                if not over_provisioned or len(robots_by_floor.get(fid, [])) <= self.min_robots_per_floor:
                    continue
                idle_candidates = [
                    r for r in robots_by_floor.get(fid, [])
                    if r.state == RobotState.IDLE and (tick - r.last_relocated_tick) >= self.cooldown_ticks
                    and r.battery >= self.min_battery_for_relocation
                ]
                if idle_candidates:
                    donor_fid = fid
                    donor_robot = idle_candidates[0]
                    break
            if donor_fid is None:
                continue

            if donor_robot.relocate_to(need_fid):
                donor_robot.last_relocated_tick = tick
                robots_by_floor[donor_fid].remove(donor_robot)
                robots_by_floor.setdefault(need_fid, []).append(donor_robot)
                self.relocations.append((tick, donor_robot.robot_id, donor_fid, need_fid))


def _is_bay(floor, cell):
    """货梯厅('L')是多机停靠区:允许多台机器人同时在此等候/出入,不互斥。"""
    return floor.grid[cell[0]][cell[1]] == 'L'


def _robot_num(r):
    return int("".join(ch for ch in r.robot_id if ch.isdigit()) or 0)


def _try_unjam(r, floor_robots, floor, tick, patience, stats):
    """
    机器人连续多步被挡住时的解堵手段:
    1. 绕行:把其他机器人当前所在的格子当作障碍,重新规划到同一终点的路线;
    2. 让路:窄通道里正面相遇、没有绕行路线时,"本相位"的一半机器人先退到
       旁边的空格(另一半不动),避免双方同时后退造成来回震荡。
    """
    goal = r.path[-1]
    obstacles = {o.pos for o in floor_robots if o is not r and not _is_bay(floor, o.pos)}
    obstacles.discard(r.pos)
    occupied_all = {o.pos for o in floor_robots if o is not r}
    route = floor.bfs_path(r.pos, goal, blocked=obstacles)
    # 只有"首步真的是空格"的路线才算有效绕行(终点被占时原路线首步仍会被挡)
    if route and len(route) > 1 and route[1] not in occupied_all:
        r.path, r.path_idx = route, 0
        if stats is not None:
            stats["replan"] += 1
        return
    if r.blocked_streak >= patience * 2 and (_robot_num(r) + tick // 7) % 2 == 0:
        occupied = {o.pos for o in floor_robots if o is not r}
        free = [c for c in floor.walkable_neighbors(r.pos)
                if c not in occupied and floor.grid[c[0]][c[1]] not in ('Q', 'C')]
        if free:
            nb = free[(tick + r.blocked_streak) % len(free)]
            tail = floor.bfs_path(nb, goal) or [nb]
            r.path, r.path_idx = [r.pos, nb] + tail[1:], 0
            if stats is not None:
                stats["yield"] += 1


def resolve_collisions(robots, tick=0, tie_break_rotate_period=7, patience=2, stats=None):
    """
    对同一楼层内所有"行走中"的机器人做一次碰撞避让消解。

    规则:
    - 当前不会挪动的机器人(非 WALKING,或已到本段终点)视为"占着不走",其所在格子
      对其他机器人是禁区——但货梯厅('L')是多机停靠区,不受此限。
    - 两台机器人抢同一个(非停靠区)格子,按优先级裁决,输的一方原地等待;
      优先方向每隔 tie_break_rotate_period 步整体反转一次,避免"编号小的永远赢"
      造成的链式死锁。
    - **迎面互换位置视为冲突**(此前会直接穿过对方,等于穿模):低优先级一方等待,
      高优先级一方随后因目标格被占用而级联等待;双方都已连续等待 patience*2 步
      仍无路可绕时(单格宽的货架内通道),允许人形机器人侧身错开一次(计入 pass)。
    - 被挡住的状态向后级联传播(模拟窄通道里排队)。
    - 连续被挡住 patience 步后触发解堵:先尝试绕行,窄通道无路可绕则让路退让,
      避免多台机器人互相挡成全局死锁(压力测试中曾出现 17 台机器人全部卡死)。

    stats: 可选的 {"replan":0, "yield":0, "pass":0} 计数字典,用于统计解堵次数。
    """
    by_floor = {}
    for r in robots:
        by_floor.setdefault(r.floor_id, []).append(r)

    for fid, floor_robots in by_floor.items():
        floor = floor_robots[0].building.floors[fid]
        moving = [r for r in floor_robots
                  if r.state == RobotState.WALKING and r.path_idx < len(r.path) - 1]
        moving_ids = {id(r) for r in moving}
        still_positions = {r.pos for r in floor_robots
                           if id(r) not in moving_ids and not _is_bay(floor, r.pos)}
        blocked = set()
        passing = set()    # 本步获准"侧身错开"的机器人(不会被挡)
        reserved = {}      # 格子 -> 获准进入它的机器人编号(其他人不得抢)
        reverse_priority = (tick // tie_break_rotate_period) % 2 == 1

        def block(r):
            if r.robot_id in passing:
                return False
            if r.robot_id not in blocked:
                blocked.add(r.robot_id)
                if not _is_bay(floor, r.pos):
                    still_positions.add(r.pos)
                return True
            return False

        # 迎面互换位置: 先找出所有迎面对
        by_pos = {r.pos: r for r in moving}
        face_pairs = []
        seen = set()
        for r in moving:
            nxt = r.peek_next_cell()
            o = by_pos.get(nxt)
            if (o is not None and o is not r and o.peek_next_cell() == r.pos
                    and not _is_bay(floor, nxt) and not _is_bay(floor, r.pos)):
                key = tuple(sorted([r.robot_id, o.robot_id]))
                if key not in seen:
                    seen.add(key)
                    face_pairs.append((r, o))
        # 双方都已连续等待 patience*2 步仍无路可绕(单格宽通道)时:允许侧身错开,
        # 并"预留"双方要进入的格子,优先于普通的抢格裁决
        for r, o in face_pairs:
            if min(r.blocked_streak, o.blocked_streak) >= patience * 2:
                passing.update([r.robot_id, o.robot_id])
                reserved[o.pos] = r.robot_id
                reserved[r.pos] = o.robot_id
                if stats is not None:
                    stats["pass"] += 1
        # 其余迎面对: 输家(按轮换优先级)先被挡住
        for r, o in face_pairs:
            if r.robot_id in passing:
                continue
            pair = sorted([r, o], key=lambda x: x.robot_id)
            loser = pair[0] if reverse_priority else pair[1]
            block(loser)

        for _ in range(len(moving) + 2):
            changed = False
            contenders = {}
            for r in moving:
                if r.robot_id in blocked:
                    continue
                contenders.setdefault(r.peek_next_cell(), []).append(r)

            for cell, wanting in contenders.items():
                if _is_bay(floor, cell):
                    continue  # 停靠区不互斥
                if cell in reserved:
                    for r in wanting:
                        if r.robot_id != reserved[cell]:
                            changed |= block(r)
                    continue
                if cell in still_positions:
                    for r in wanting:
                        changed |= block(r)
                    continue
                if len(wanting) > 1:
                    ordered = sorted(wanting, key=lambda x: x.robot_id)
                    losers = ordered[:-1] if reverse_priority else ordered[1:]
                    for r in losers:
                        changed |= block(r)
            if not changed:
                break

        for r in floor_robots:
            if id(r) not in moving_ids:
                r.blocked_streak = 0
                continue
            if r.robot_id in blocked:
                r.blocked_streak += 1
            else:
                r.blocked_streak = 0
            r.blocked_this_tick = r.robot_id in blocked
            if r.blocked_this_tick and r.blocked_streak >= patience \
                    and (r.blocked_streak - patience) % 2 == 0:
                _try_unjam(r, floor_robots, floor, tick, patience, stats)


class WarehouseBuildingSimulation:
    """N 层仓库 + 多货梯 + 电量管理 + 碰撞避让的整体仿真循环。"""

    def __init__(self, building, floor_robot_counts, seed=42,
                 rebalance_min_robots_per_floor=1, rebalance_check_interval=20,
                 rebalance_cooldown_ticks=40, rebalance_imbalance_margin=0.15,
                 rebalance_urgency_weight=0.5, rebalance_trend_weight=0.5,
                 rebalance_history_len=5, rebalance_min_battery=35.0,
                 inbound_rate=0.12, outbound_rate=0.12,
                 transfer_rate=0.05, transfer_back_rate=0.02,
                 inbound_rate_by_floor=None, outbound_rate_by_floor=None,
                 low_battery_threshold=25.0, battery_check_interval=5,
                 min_battery_to_work=25.0, extra_task_source=None,
                 rescue_ticks=40, robot_kwargs=None):
        # 注意:min_battery_to_work 应 >= low_battery_threshold,否则调度器会在
        # 电量管理器反应过来之前,抢先把刚空闲的低电量机器人派去干新任务。
        """
        floor_robot_counts: {floor_id: n_robots} 每层初始部署的机器人数量。
        extra_task_source: 可选的额外任务来源(例如 CsvOrderSource 实例),
                             需实现 maybe_generate(tick) -> list[Task] 接口。
                             每个 tick 会与随机任务生成器的结果合并。
        """
        self.building = building
        self.rng = random.Random(seed)
        self.tick = 0
        self.min_battery_to_work = min_battery_to_work
        self.rescue_ticks = rescue_ticks   # 抛锚后多少步被救援(拖去充电位)
        self.strand_events = []   # [(tick, robot_id, floor_id, task_id 或 None, 是否重新排队)]
        self.rescues = []         # [(tick, robot_id, floor_id)]
        self.failed_log = []      # 因抛锚而失败(已取货)的任务
        self.requeued_count = 0
        self.park_moves = 0        # 空闲机器人从出入库站挪去停靠的次数

        self.robot_kwargs = dict(robot_kwargs or {})   # 透传给 HumanoidRobot,例如 drain_per_walk_cell
        self.robots = self._spawn_robots(floor_robot_counts)
        self.task_generator = TaskGenerator(
            building, rng=self.rng, inbound_rate=inbound_rate, outbound_rate=outbound_rate,
            transfer_rate=transfer_rate, transfer_back_rate=transfer_back_rate,
            inbound_rate_by_floor=inbound_rate_by_floor, outbound_rate_by_floor=outbound_rate_by_floor,
        )
        self.extra_task_source = extra_task_source
        self.rebalancer = Rebalancer(building,
                                      min_robots_per_floor=rebalance_min_robots_per_floor,
                                      check_interval=rebalance_check_interval,
                                      cooldown_ticks=rebalance_cooldown_ticks,
                                      imbalance_margin=rebalance_imbalance_margin,
                                      urgency_weight=rebalance_urgency_weight,
                                      trend_weight=rebalance_trend_weight,
                                      history_len=rebalance_history_len,
                                      min_battery_for_relocation=rebalance_min_battery)
        self.battery_manager = BatteryManager(building,
                                               low_battery_threshold=low_battery_threshold,
                                               check_interval=battery_check_interval)
        self.collision_stats = {"replan": 0, "yield": 0, "pass": 0}  # 碰撞解堵统计
        self.pending_tasks = []
        self.completed_log = []
        self.history = []  # 每个 tick 的快照(机器人位置/状态 + 货梯组状态),供可视化使用

    def _spawn_robots(self, floor_robot_counts):
        robots = []
        counter = 1
        for floor_id, n in floor_robot_counts.items():
            starts = self.building.floor_idle_positions(floor_id, n)
            for i in range(n):
                robots.append(HumanoidRobot(f"H{counter}", self.building, floor_id, starts[i], **self.robot_kwargs))
                counter += 1
        return robots

    def _park_idle_robots(self):
        """
        空闲机器人如果正站在入库站('I')或出库站('O')上,就走到中部宽通道(中间两行)的空格停靠。
        出入库站都是单格,机器人做完任务就原地待命会把站点堵死——曾观测到一台电量充足的空闲机器人
        在出库站上一动不动,后面要送货的机器人干等 50 步以上(此前压力场景里最长 36 步的卡顿多半也是它)。
        """
        occupied = {}
        for r in self.robots:
            occupied.setdefault(r.floor_id, set()).add(r.pos)
        for r in self.robots:
            if r.state != RobotState.IDLE:
                continue
            fl = self.building.floors[r.floor_id]
            if fl.grid[r.pos[0]][r.pos[1]] not in ("I", "O"):
                continue
            mid = fl.n_rows // 2
            taken = occupied[r.floor_id]
            cands = [(row, c) for row in (mid - 1, mid) for c in range(fl.n_cols)
                     if fl.grid[row][c] == "." and (row, c) not in taken]
            if not cands:
                continue
            target = min(cands, key=lambda c: abs(c[0] - r.pos[0]) + abs(c[1] - r.pos[1]))
            path = fl.bfs_path(r.pos, target)
            if not path or len(path) < 2:
                continue
            taken.add(target)
            r.plan = deque([{"type": "walk", "path": path}])
            r.task = None
            r._advance_plan()
            self.park_moves += 1

    def run(self, n_ticks=300):
        for _ in range(n_ticks):
            self.step()

    def step(self):
        self.tick += 1

        # 1. 生成新任务(随机到达率 + 可选的真实订单数据源)
        new_tasks = self.task_generator.maybe_generate(self.tick)
        if self.extra_task_source is not None:
            new_tasks = new_tasks + self.extra_task_source.maybe_generate(self.tick)
        self.rebalancer.record_demand(new_tasks)
        self.pending_tasks.extend(new_tasks)

        # 2. 调度:把待分配任务指派给预估耗时最小的空闲机器人(全楼层统一调度)
        energy_starved = []
        self.pending_tasks = Scheduler.assign(self.pending_tasks, self.robots, self.building,
                                               min_battery_to_work=self.min_battery_to_work,
                                               energy_starved=energy_starved)

        # 3. 电量管理优先于再平衡:空闲且电量低的机器人先派去充电,
        #    避免再平衡策略抢走一台本该去充电的低电量机器人。
        self.battery_manager.maybe_send_to_charge(self.tick, self.robots, top_up=bool(energy_starved))

        # 4. 跨层再平衡:综合到达率+积压紧急度+趋势预测,判断是否需要主动调配机器人
        self.rebalancer.maybe_rebalance(self.tick, self.robots, self.pending_tasks)

        # 4b. 停靠:空闲机器人别占着出入库站
        self._park_idle_robots()

        # 5. 碰撞避让:对所有行走中的机器人做一次全局冲突消解
        resolve_collisions(self.robots, tick=self.tick, stats=self.collision_stats)

        # 6. 机器人各推进一步,检测刚完成的任务
        for r in self.robots:
            r.step()
            if r.last_completed_task is not None:
                r.last_completed_task.done_tick = self.tick
                self.completed_log.append(r.last_completed_task)
                r.last_completed_task = None
            if r.state == RobotState.STRANDED and r.stranded_ticks == 0:   # 本 tick 刚抛锚
                t = r.last_failed_task
                r.last_failed_task = None
                self.strand_events.append((self.tick, r.robot_id, r.floor_id,
                                           t.task_id if t else None, bool(t and r.failed_requeue)))
                if t is not None:
                    if r.failed_requeue:
                        self.pending_tasks.append(t)   # 没动过库存,重新排队,等待时间照旧累计
                        self.requeued_count += 1
                    else:
                        self.failed_log.append(t)

        # 6b. 救援:抛锚满 rescue_ticks 步且本层有空闲充电位,就拖过去充电
        for r in self.robots:
            if r.state == RobotState.STRANDED and r.stranded_ticks >= self.rescue_ticks:
                fl = self.building.floors[r.floor_id]
                if fl.has_free_charge_slot():
                    r.rescue_to_charge(fl.reserve_charge(r))
                    self.rescues.append((self.tick, r.robot_id, r.floor_id))

        # 7. 货梯组推进一步(每台货梯各自排队接载 / 运行 / 到站)
        self.building.lift_group.step()

        # 8. 记录快照(可视化用)
        snapshot = {
            "tick": self.tick,
            "robots": [
                (r.robot_id, r.floor_id, r.pos, r.state.value, bool(r.carrying),
                 r.is_relocating, r.is_charging_trip, round(r.battery_pct))
                for r in self.robots
            ],
            "lifts": self.building.lift_group.snapshot(),
            "pending": len(self.pending_tasks),
        }
        self.history.append(snapshot)

    # ---------------- 统计 ----------------
    def summary(self):
        n_done = len(self.completed_log)
        if n_done:
            durations = [t.done_tick - t.created_tick for t in self.completed_log]
            avg_duration = sum(durations) / n_done
        else:
            avg_duration = 0

        by_type = {}
        for t in self.completed_log:
            by_type[t.task_type] = by_type.get(t.task_type, 0) + 1

        utilization = {
            r.robot_id: round(r.busy_ticks / self.tick, 3) if self.tick else 0
            for r in self.robots
        }
        final_floor_distribution = {}
        for r in self.robots:
            final_floor_distribution[r.floor_id] = final_floor_distribution.get(r.floor_id, 0) + 1

        relocations_by_direction = {}
        for _, _, from_fid, to_fid in self.rebalancer.relocations:
            key = f"{from_fid}F->{to_fid}F"
            relocations_by_direction[key] = relocations_by_direction.get(key, 0) + 1

        battery_final = {r.robot_id: round(r.battery_pct, 1) for r in self.robots}
        charge_cycles_total = sum(r.charge_cycles for r in self.robots)

        return {
            "total_ticks": self.tick,
            "tasks_completed": n_done,
            "tasks_completed_by_type": by_type,
            "avg_task_duration_ticks": round(avg_duration, 2),
            "pending_at_end": len(self.pending_tasks),
            "robot_utilization": utilization,
            "total_lift_rides": sum(r.lift_rides for r in self.robots),
            "robot_final_floor_distribution": final_floor_distribution,
            "total_rebalance_relocations": len(self.rebalancer.relocations),
            "rebalance_relocations_by_direction": relocations_by_direction,
            "battery_final_pct": battery_final,
            "total_charge_cycles": charge_cycles_total,
            "total_charge_trips": len(self.battery_manager.charge_trips),
            "charge_denied_no_slot": self.battery_manager.denied,
            "charge_wait_avg_ticks": round(sum(self.battery_manager.wait_ticks) / len(self.battery_manager.wait_ticks), 1)
                                     if self.battery_manager.wait_ticks else 0,
            "charge_wait_max_ticks": max(self.battery_manager.wait_ticks, default=0),
            "idle_park_moves": self.park_moves,
            "stranded_events": len(self.strand_events),
            "stranded_robot_ticks": sum(r.total_stranded_ticks for r in self.robots),
            "rescues": len(self.rescues),
            "tasks_requeued_after_strand": self.requeued_count,
            "tasks_failed_after_strand": len(self.failed_log),
            "collision_replans": self.collision_stats["replan"],
            "collision_yields": self.collision_stats["yield"],
            "collision_passes": self.collision_stats["pass"],
        }
