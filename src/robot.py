# -*- coding: utf-8 -*-
"""
人形机器人建模模块(支持跨楼层作业 / 电量管理 / 碰撞避让)
=============================================================
机器人持有一个"计划(plan)"——由多段"行走 / 动作(抓取、放置) / 乘梯 / 充电"
组成的有序步骤列表。调度器根据任务的取货楼层/放货楼层生成对应计划;
再平衡策略(Rebalancer)用"再平衡移动计划"把机器人派去另一楼层;
电量管理器(BatteryManager)用"充电计划"把低电量机器人派去本层充电站。

状态机(RobotState):
    IDLE            空闲,等待调度
    WALKING         行走中(前往取货点/放货点/货梯口/充电站)
    GRASPING        抓取动作中
    PLACING         放置动作中
    WAITING_LIFT    已到达货梯口,排队等待乘梯
    RIDING_LIFT     乘梯运行中(由 Lift 驱动楼层切换)
    CHARGING        在充电站补充电量中
    STRANDED        电量耗尽抛锚(硬约束):原地不动、占着格子,等救援拖去充电位

碰撞避让:每个仿真步,WarehouseBuildingSimulation 会先调用
`peek_next_cell()` 收集所有行走中机器人"下一步想去的格子",做一次全局冲突
消解(resolve_collisions),把被挡住的机器人标记为 `blocked_this_tick`——
这类机器人在 `step()` 时会跳过本步移动,原地等待,下一 tick 再重试。
"""
from enum import Enum
from collections import deque

from warehouse import SHELF_LEVEL_TIME_MULTIPLIER


class RobotState(Enum):
    IDLE = "空闲"
    WALKING = "行走中"
    GRASPING = "抓取中"
    PLACING = "放置中"
    WAITING_LIFT = "等待货梯"
    RIDING_LIFT = "乘梯中"
    CHARGING = "充电中"
    STRANDED = "抛锚"        # 电量耗尽,原地动弹不得,等待救援拖去充电位


class HumanoidRobot:
    """
    人形机器人。

    building: 所属的 Building 对象(可访问 building.floors / building.lift_group)。
    floor_id: 机器人当前所在楼层编号。
    walk_speed: 每个仿真步可以沿路径前进的格数。
    grasp_ticks / place_ticks: 抓取 / 放置动作的基础耗时(体现双臂操作);
                                实际耗时会按货架高度层级(level)再乘一个系数。
    carry_capacity: 单次任务最多可携带的件数。
    max_battery / battery: 电量上限 / 当前电量(0~100,百分比语义)。
    drain_per_walk_cell: 每移动一格消耗的电量。
    drain_per_action_tick: 每个抓取/放置动作步消耗的电量(较小,体现持续运行能耗)。
    charge_per_tick: 充电站每步能补充的电量。
    """

    def __init__(self, robot_id, building, floor_id, start_pos, walk_speed=1,
                 grasp_ticks=3, place_ticks=2, carry_capacity=3,
                 max_battery=100.0, drain_per_walk_cell=0.35,
                 drain_per_action_tick=0.1, charge_per_tick=6.0):
        self.robot_id = robot_id
        self.building = building
        self.floor_id = floor_id
        self.pos = start_pos
        self.walk_speed = walk_speed
        self.grasp_ticks = grasp_ticks
        self.place_ticks = place_ticks
        self.carry_capacity = carry_capacity

        self.max_battery = max_battery
        self.battery = max_battery
        self.drain_per_walk_cell = drain_per_walk_cell
        self.drain_per_action_tick = drain_per_action_tick
        self.charge_per_tick = charge_per_tick
        self.charge_target = max_battery * 0.9  # 充到 90% 即视为充满,提前让位

        self.state = RobotState.IDLE
        self.task = None
        self.plan = deque()
        self.current_step = None
        self.path = []
        self.path_idx = 0
        self.action_timer = 0
        self.carrying = []
        self.lift_dest_floor = None
        self.lift_instance = None  # 当前正在乘坐的具体 Lift 实例(多货梯场景下用于到站回调)

        self.is_relocating = False  # 当前是否在执行"跨层再平衡"移动(而非具体任务)
        self.is_charging_trip = False  # 当前是否在执行"前往充电"的移动
        self.last_relocated_tick = -10**9  # 上次被再平衡调配的仿真步,用于冷却判断
        self.relocation_count = 0

        self.blocked_this_tick = False  # 本 tick 是否因碰撞避让被阻挡,跳过移动
        self.blocked_streak = 0  # 连续被阻挡的步数,用于触发绕行/让路

        self.last_completed_task = None  # 本 tick 刚完成的任务,供仿真循环读取后清空
        self.completed_tasks = 0
        self.total_walk_steps = 0
        self.busy_ticks = 0
        self.lift_rides = 0
        self.charge_cycles = 0

        # 抛锚(电量耗尽)相关
        self.last_failed_task = None   # 本 tick 因抛锚而中断的任务,供仿真循环读取后清空
        self.failed_requeue = False    # 该任务能否重新排队(还没取货=没动过库存,可以)
        self.strand_count = 0          # 累计抛锚次数
        self.stranded_ticks = 0        # 本次抛锚已过多少步(用来决定何时被救援)
        self.total_stranded_ticks = 0  # 累计抛锚步数
        self.rescue_count = 0          # 累计被救援次数

    # ------------------------------------------------------------------
    @property
    def battery_pct(self):
        return self.battery / self.max_battery * 100.0

    def assign_task(self, task):
        plan = self.building.build_plan(self, task)
        if plan is None:
            return False
        self.task = task
        self.plan = deque(plan)
        self._advance_plan()
        return True

    def relocate_to(self, dest_floor_id):
        """
        跨层再平衡:不对应具体业务任务,只是把机器人从当前楼层移动到
        dest_floor_id,到达后就地转为空闲、等待该层的调度。
        由 Rebalancer 在发现楼层间运力失衡时调用。
        """
        if dest_floor_id == self.floor_id:
            return False
        plan = self.building.build_relocation_plan(self, dest_floor_id)
        if plan is None:
            return False
        self.task = None
        self.plan = deque(plan)
        self.is_relocating = True
        self.relocation_count += 1
        self._advance_plan()
        return True

    def go_charge(self):
        """
        电量管理:派机器人前往本层充电站充电。完成后自动回到空闲状态。
        由 BatteryManager 在发现机器人电量低于阈值时调用。
        """
        plan = self.building.build_charge_plan(self)
        if plan is None:
            return False
        self.task = None
        self.plan = deque(plan)
        self.is_charging_trip = True
        self._advance_plan()
        return True

    def _advance_plan(self):
        """从计划队列中取出下一步并开始执行;计划为空则视为任务完成。"""
        if not self.plan:
            if self.task is not None:
                self.completed_tasks += 1
                self.last_completed_task = self.task
                self.task = None
            self.is_relocating = False
            self.is_charging_trip = False
            self.state = RobotState.IDLE
            return

        step = self.plan.popleft()
        self.current_step = step

        if step["type"] in ("walk_lobby", "walk_charge", "walk_exit"):
            # 运行时才决定目的地:排队位/充电位按"此刻谁空着"来预定,不会提前很久占着
            floor = self.building.floors[self.floor_id]
            if step["type"] == "walk_lobby":
                goal = floor.reserve_lobby(self) or floor.stations["lift"]
            elif step["type"] == "walk_charge":
                goal = floor.reserve_charge(self) or floor.stations["charge"]
            else:  # walk_exit: 从凹槽里走出来,站到正上方的主通道格
                goal = (self.pos[0] - 1, self.pos[1])
                if not floor.is_walkable(*goal):
                    goal = self.building.floor_idle_pos(self.floor_id)
            self.path = floor.bfs_path(self.pos, goal) or [self.pos]
            self.path_idx = 0
            self.state = RobotState.WALKING
            if len(self.path) <= 1:
                self._advance_plan()
        elif step["type"] == "walk":
            self.path = step["path"]
            self.path_idx = 0
            self.state = RobotState.WALKING
            if len(self.path) <= 1:
                self._advance_plan()
        elif step["type"] == "action":
            self.action_timer = step["ticks"]
            self.state = RobotState.GRASPING if step["name"] == "grasp" else RobotState.PLACING
        elif step["type"] == "lift":
            self.lift_dest_floor = step["dest_floor"]
            self.lift_instance = self.building.lift_group.request(self, step["dest_floor"])
            self.state = RobotState.WAITING_LIFT
        elif step["type"] == "charge":
            self.state = RobotState.CHARGING

    def peek_next_cell(self):
        """
        行走中,返回本步"想要移动到"的下一格(用于碰撞检测)。
        非行走状态或已到终点,返回当前位置(视为不会挪动)。
        """
        if self.state != RobotState.WALKING:
            return self.pos
        if self.path_idx >= len(self.path) - 1:
            return self.pos
        next_idx = min(self.path_idx + self.walk_speed, len(self.path) - 1)
        return self.path[next_idx]

    def step(self):
        """推进一个仿真步。"""
        if self.state == RobotState.IDLE:
            self.last_completed_task = None
            self.blocked_this_tick = False
            return

        if self.state == RobotState.STRANDED:
            self.stranded_ticks += 1
            self.total_stranded_ticks += 1
            self.blocked_this_tick = False
            return

        self.busy_ticks += 1

        if self.state == RobotState.WALKING:
            self._walk_step()
        elif self.state in (RobotState.GRASPING, RobotState.PLACING):
            self._action_step()
        elif self.state == RobotState.CHARGING:
            self._charge_step()
        # WAITING_LIFT / RIDING_LIFT 状态下机器人自身不做任何事,
        # 完全由 LiftGroup/Lift.step() 驱动(排队、接载、运行、到达)

        self.blocked_this_tick = False

    # ------------------------------------------------------------------
    def _walk_step(self):
        if self.blocked_this_tick:
            return  # 本 tick 被碰撞避让挡住,原地等待,不消耗电量

        moved = 0
        while moved < self.walk_speed and self.path_idx < len(self.path) - 1:
            self.path_idx += 1
            self.pos = self.path[self.path_idx]
            self.total_walk_steps += 1
            self.battery = max(0.0, self.battery - self.drain_per_walk_cell)
            moved += 1
            if self.battery <= 0.0:
                # 例外:恰好在走向充电位的最后一步耗尽,允许进位充电,不算抛锚
                at_end = self.path_idx >= len(self.path) - 1
                if not (self.is_charging_trip and at_end):
                    self._strand()
                    return

        if self.path_idx >= len(self.path) - 1:
            self._advance_plan()

    def _action_step(self):
        self.action_timer -= 1
        self.battery = max(0.0, self.battery - self.drain_per_action_tick)
        if self.battery <= 0.0 and self.action_timer > 0:
            self._strand()   # 动作做到一半没电了(最后一步的动作允许做完)
            return
        if self.action_timer <= 0:
            step = self.current_step
            if step["name"] == "grasp":
                qty = min(self.task.qty, self.carry_capacity)
                self.carrying = step["fn"](qty)
            elif step["name"] == "place":
                step["fn"](self.carrying)
                self.carrying = []
            self._advance_plan()

    def _charge_step(self):
        self.battery = min(self.max_battery, self.battery + self.charge_per_tick)
        if self.battery >= self.charge_target:
            self.charge_cycles += 1
            self.building.floors[self.floor_id].release_charge(self)
            self._advance_plan()

    def _strand(self):
        """
        电量耗尽的硬约束:原地抛锚,不再移动、不再接任务,且占着当前格子(会挡路,别人要绕行)。
        手上的任务中断:还没取货(没动过库存)的可以重新排队;已经取了货的任务算失败,
        手里的货视为需要人工处理,不再回库(模型里不会凭空复原库存)。
        """
        self.strand_count += 1
        self.stranded_ticks = 0
        if self.task is not None:
            self.last_failed_task = self.task
            self.failed_requeue = not self.carrying
        floor = self.building.floors[self.floor_id]
        floor.release_lobby(self)
        floor.release_charge(self)
        self.task = None
        self.plan.clear()
        self.carrying = []
        self.is_relocating = False
        self.is_charging_trip = False
        self.path, self.path_idx = [], 0
        self.state = RobotState.STRANDED

    def rescue_to_charge(self, slot):
        """救援:把抛锚的机器人拖到本层一个空闲充电位开始充电,充好后自己走出凹槽。"""
        self.pos = slot
        self.rescue_count += 1
        self.plan = deque([{"type": "walk_exit"}])
        self.is_charging_trip = True
        self.state = RobotState.CHARGING

    def on_lift_arrival(self):
        """由 Lift 在机器人到达目标楼层后调用:更新统计并继续执行计划。"""
        self.lift_rides += 1
        self.lift_instance = None
        self._advance_plan()

    @staticmethod
    def action_ticks_for_level(base_ticks, level):
        """按货架高度层级(0/1/2)计算实际动作耗时(四舍五入,至少 1 步)。"""
        multiplier = SHELF_LEVEL_TIME_MULTIPLIER.get(level, 1.0)
        return max(1, round(base_ticks * multiplier))

    def __repr__(self):
        return (f"HumanoidRobot({self.robot_id}, floor={self.floor_id}, pos={self.pos}, "
                f"state={self.state.value}, battery={self.battery:.0f}%, "
                f"task={self.task.task_id if self.task else None})")
