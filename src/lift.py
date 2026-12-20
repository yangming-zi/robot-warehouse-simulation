# -*- coding: utf-8 -*-
"""
货梯建模模块(支持多台货梯 + 优先级调度)
============================================
单台货梯(Lift)是连接若干楼层的公共资源:每次只能停在一个楼层,
空闲且所在楼层有等待的机器人时按容量上限批量接载,然后运行到目标楼层。

LiftGroup 把多台 Lift 组合成一个"货梯组",对外表现为一个统一入口:
机器人到达本层货梯厅后调用 `LiftGroup.request()`,由货梯组挑选"预计
最快能来接走它"的那一台货梯,并把它加入该货梯的等待队列。

同一台货梯的等待队列按"优先级"排序后再按容量接载,而不是单纯先到先得:
携带具体业务任务的机器人,按其任务创建时间排队(更早创建的任务更紧急,
先上梯);没有具体任务、只是在执行跨层再平衡/充电位移的机器人优先级最低,
始终让位给真正在执行业务任务的机器人。
"""


class Lift:
    """单台货梯。"""

    def __init__(self, lift_id, floor_ids, travel_ticks=5, capacity=2):
        self.lift_id = lift_id
        self.floor_ids = list(floor_ids)
        self.travel_ticks = travel_ticks
        self.capacity = capacity

        self.current_floor = self.floor_ids[0]
        self.target_floor = None  # 非 None 表示正在移动中
        self.timer = 0

        self.riders = []  # 当前轿厢内的机器人列表
        self.floors = None  # 由 Building 注入:{floor_id: Floor},用于释放排队位、把乘客挪到货梯口
        self.queue = {fid: [] for fid in self.floor_ids}  # 各楼层等待乘梯的机器人

    def enqueue(self, robot):
        self.queue[robot.floor_id].append(robot)

    def queue_len(self, floor_id):
        return len(self.queue.get(floor_id, []))

    @staticmethod
    def _priority_key(robot):
        """
        数值越小优先级越高。携带具体业务任务的机器人按任务创建时间排序
        (越早创建的任务越紧急);没有任务(再平衡/充电位移)的机器人统一
        给一个很大的基数,排在所有业务任务之后。
        """
        if robot.task is not None:
            return robot.task.created_tick
        return 10**9

    def step(self):
        from robot import RobotState

        if self.target_floor is not None:
            self.timer -= 1
            if self.timer <= 0:
                self.current_floor = self.target_floor
                self.target_floor = None
                arrived = [r for r in self.riders if r.lift_dest_floor == self.current_floor]
                self.riders = [r for r in self.riders if r not in arrived]
                for r in arrived:
                    r.floor_id = self.current_floor
                    if self.floors is not None:
                        r.pos = self.floors[self.current_floor].stations["lift"]
                    r.on_lift_arrival()
            return

        # 货梯静止在 current_floor:按优先级接载本层等待的机器人
        waiting = self.queue.get(self.current_floor, [])
        capacity_left = self.capacity - len(self.riders)
        if waiting and capacity_left > 0:
            waiting_sorted = sorted(waiting, key=self._priority_key)
            boarding = waiting_sorted[:capacity_left]
            boarding_ids = {id(r) for r in boarding}
            self.queue[self.current_floor] = [r for r in waiting if id(r) not in boarding_ids]
            for r in boarding:
                r.state = RobotState.RIDING_LIFT
                if self.floors is not None:
                    fl = self.floors[r.floor_id]
                    fl.release_lobby(r)               # 腾出排队位给后面的人
                    r.pos = fl.stations["lift"]       # 上梯后站在货梯口
            self.riders.extend(boarding)

        dest_needed = None
        if self.riders:
            dest_needed = self.riders[0].lift_dest_floor
        else:
            for fid in self.floor_ids:
                if fid != self.current_floor and self.queue[fid]:
                    dest_needed = fid
                    break

        if dest_needed is not None and dest_needed != self.current_floor:
            self.target_floor = dest_needed
            self.timer = self.travel_ticks

    def status_text(self):
        if self.target_floor is not None:
            return (f"{self.lift_id} 运行中 {self.current_floor}→{self.target_floor} "
                    f"(剩{self.timer}步, 载{len(self.riders)}人)")
        waiting_total = sum(len(v) for v in self.queue.values())
        return f"{self.lift_id} 停靠 {self.current_floor}层 (等待{waiting_total}人)"


class LiftGroup:
    """
    多台货梯组成的货梯组,对外表现为单一入口。

    路由策略:机器人到达货梯厅请求乘梯时,货梯组估算每台货梯"最快能到
    本层接走它"所需的步数(已停在本层且有空位 → 0;停在其他楼层 → 单程
    耗时;正在运行中 → 剩余运行时间 + 可能的再次调度耗时),加上该梯在
    本层队列的排队长度作为次要考量,选择估算最小的一台。
    """

    def __init__(self, lifts):
        self.lifts = list(lifts)
        self.floor_ids = sorted({fid for lift in self.lifts for fid in lift.floor_ids})
        # 供 Building.estimate_cost 等处使用的"典型单程耗时"(假设各梯一致)
        self.travel_ticks = self.lifts[0].travel_ticks if self.lifts else 5

    def request(self, robot, dest_floor):
        """为机器人挑选最合适的货梯并把它加入该梯队列,返回被选中的 Lift 实例。"""
        candidates = [lift for lift in self.lifts if robot.floor_id in lift.floor_ids]
        if not candidates:
            candidates = self.lifts
        best = min(candidates, key=lambda lift: self._eta(lift, robot.floor_id) + 0.1 * lift.queue_len(robot.floor_id))
        best.enqueue(robot)
        return best

    @staticmethod
    def _eta(lift, floor_id):
        """估算这台货梯到达 floor_id 并可以开始接客所需的步数(越小越优先选用)。"""
        if lift.target_floor is None:
            return 0 if lift.current_floor == floor_id else lift.travel_ticks
        # 正在运行中:先跑完当前行程,如果目的地恰好是需要的楼层则到此为止,
        # 否则还要再跑一趟单程。
        remaining = lift.timer
        if lift.target_floor == floor_id:
            return remaining
        return remaining + lift.travel_ticks

    def step(self):
        for lift in self.lifts:
            lift.step()

    def status_text(self):
        return " | ".join(lift.status_text() for lift in self.lifts)

    def snapshot(self):
        """供可视化使用:每台货梯的状态快照列表。"""
        return [
            {
                "lift_id": lift.lift_id,
                "current_floor": lift.current_floor,
                "target_floor": lift.target_floor,
                "riders": [r.robot_id for r in lift.riders],
                "status_text": lift.status_text(),
            }
            for lift in self.lifts
        ]
