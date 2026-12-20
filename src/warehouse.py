# -*- coding: utf-8 -*-
"""
仓库建模模块
============
定义仓库楼层(Floor)、货架(Shelf)、库位(Location)以及简单的网格寻路(BFS)。

坐标系统: (row, col),原点在左上角。
网格单元类型:
    '.'  空地 / 通道,机器人可通行
    '#'  货架(Shelf),不可通行,但可在其相邻通道格对其进行存取
    'I'  入库口 / 收货站 (Inbound Station)
    'O'  出库口 / 发货站 (Outbound Station)
    'L'  货梯接驳口 (Lift Port,与其他楼层联通的垂直提升机)
    'C'  充电位 (Charging Slot,每层 4 个,位于底部凹槽内;同一时刻只服务一台)
    'Q'  货梯排队位 (Lobby Slot,每层 4 个,位于底部凹槽内,机器人在此等梯)
    'X'  实墙 (凹槽两侧封死,不可通行)
    凹槽(底部第 12 行)是死胡同:'C'/'Q' 格只有作为目的地时才会被寻路进入,
    不会出现在任何其他机器人的最短路径上,因此充电/排队不再挡主干通道。
"""
from collections import deque
import random


# 货架高度分层:人形机器人需要下蹲/平视/抬臂取货,耗时不同。
# level 0 = 低层(需下蹲),1 = 中层(最顺手),2 = 高层(需抬臂)。
SHELF_LEVEL_NAMES = {0: "低层(需下蹲)", 1: "中层", 2: "高层(需抬臂)"}
# 抓取/放置动作耗时相对基础耗时的倍数。中层最快,低层/高层都需要额外时间。
SHELF_LEVEL_TIME_MULTIPLIER = {0: 1.5, 1: 1.0, 2: 1.3}


class Location:
    """一个库位(货架上的一个格口),用于存放具体货物/托盘。"""

    def __init__(self, loc_id, row, col, capacity=20, level=1):
        self.loc_id = loc_id
        self.row = row
        self.col = col
        self.capacity = capacity
        self.level = level  # 0/1/2,见 SHELF_LEVEL_NAMES
        self.items = []  # 存放的物料/成品标识列表

    @property
    def occupied(self):
        return len(self.items)

    @property
    def is_full(self):
        return self.occupied >= self.capacity

    def put(self, sku, qty=1):
        for _ in range(qty):
            self.items.append(sku)

    def take(self, qty=1):
        taken = []
        for _ in range(min(qty, len(self.items))):
            taken.append(self.items.pop())
        return taken

    def __repr__(self):
        return (f"Location({self.loc_id} r{self.row}c{self.col} "
                f"{self.occupied}/{self.capacity} L{self.level})")


class Floor:
    """
    仓库的一个楼层。

    grid: 二维列表,每个元素是单元类型字符(见模块说明)。
    locations: dict[loc_id] -> Location,仅货架格附带的存储位
    stations: dict[name] -> (row, col),入库/出库/货梯接驳/充电站点
    """

    def __init__(self, name, n_rows, n_cols):
        self.name = name
        self.n_rows = n_rows
        self.n_cols = n_cols
        self.grid = [['.' for _ in range(n_cols)] for _ in range(n_rows)]
        self.locations = {}
        self.stations = {}
        self.lobby_slots = []     # 排队位坐标列表
        self.lobby_taken = {}     # 排队位 -> 已预定它的机器人编号
        self.charge_slots = []    # 充电位坐标列表
        self.charge_taken = {}    # 充电位 -> 已预定它的机器人编号

    # ---------- 布局构建 ----------
    def add_shelf_block(self, row_start, col_start, row_end, col_end, prefix, rng=None):
        """
        在矩形区域内铺设货架,并为每个货架格创建一个 Location。
        区域内的格子全部标记为 '#'(货架),不可通行——
        调用方应确保货架之间留出通道(本函数不会自动留巷道)。

        每个库位的货架高度层级按 (row + col) % 3 确定性分配,
        使低/中/高三种层级在货架区内大致均匀分布,结果可复现。
        """
        loc_count = 0
        for r in range(row_start, row_end + 1):
            for c in range(col_start, col_end + 1):
                self.grid[r][c] = '#'
                loc_id = f"{prefix}-{r}-{c}"
                level = (r + c) % 3
                self.locations[loc_id] = Location(loc_id, r, c, level=level)
                loc_count += 1
        return loc_count

    def add_station(self, name, row, col, symbol='I'):
        self.grid[row][col] = symbol
        self.stations[name] = (row, col)

    # ---------- 查询 ----------
    def is_walkable(self, row, col):
        if not (0 <= row < self.n_rows and 0 <= col < self.n_cols):
            return False
        return self.grid[row][col] not in ('#', 'X')

    def neighbors_of_shelf(self, row, col):
        """返回货架格四周可通行的相邻格子(机器人实际站立去存取货的位置)。"""
        candidates = [(row - 1, col), (row + 1, col), (row, col - 1), (row, col + 1)]
        return [c for c in candidates if self.is_walkable(*c)]

    # ---------- 排队位 / 充电位 ----------
    def add_lobby_slot(self, row, col):
        self.grid[row][col] = 'Q'
        self.lobby_slots.append((row, col))

    def add_charge_slot(self, row, col):
        self.grid[row][col] = 'C'
        self.charge_slots.append((row, col))

    @staticmethod
    def _nearest_free(slots, taken, pos):
        free = [c for c in slots if c not in taken]
        if not free:
            return None
        return min(free, key=lambda c: abs(c[0] - pos[0]) + abs(c[1] - pos[1]))

    def reserve_lobby(self, robot):
        """为机器人预定最近的空闲排队位;全被占满返回 None(此时退化为在货梯口多机停靠)。"""
        slot = self._nearest_free(self.lobby_slots, self.lobby_taken, robot.pos)
        if slot is not None:
            self.lobby_taken[slot] = robot.robot_id
        return slot

    def release_lobby(self, robot):
        for k in [k for k, v in self.lobby_taken.items() if v == robot.robot_id]:
            del self.lobby_taken[k]

    def has_free_charge_slot(self):
        return any(c not in self.charge_taken for c in self.charge_slots)

    def reserve_charge(self, robot):
        slot = self._nearest_free(self.charge_slots, self.charge_taken, robot.pos)
        if slot is not None:
            self.charge_taken[slot] = robot.robot_id
        return slot

    def release_charge(self, robot):
        for k in [k for k, v in self.charge_taken.items() if v == robot.robot_id]:
            del self.charge_taken[k]

    def walkable_neighbors(self, cell):
        """某格四周可通行的相邻格(用于让路/绕行)。"""
        r, c = cell
        return [x for x in [(r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)] if self.is_walkable(*x)]

    def random_empty_location(self, rng=None):
        rng = rng or random
        candidates = [loc for loc in self.locations.values() if not loc.is_full]
        return rng.choice(candidates) if candidates else None

    def random_nonempty_location(self, rng=None):
        rng = rng or random
        candidates = [loc for loc in self.locations.values() if loc.occupied > 0]
        return rng.choice(candidates) if candidates else None

    # ---------- 寻路 ----------
    def bfs_path(self, start, goal, blocked=None):
        """
        在网格上做 BFS 最短路径搜索。
        start/goal 为可通行格 (row, col)。返回路径点列表(含起点终点),
        若不可达返回 None。
        """
        if start == goal:
            return [start]
        visited = {start}
        queue = deque([start])
        parent = {}
        while queue:
            cur = queue.popleft()
            for d in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
                nxt = (cur[0] + d[0], cur[1] + d[1])
                if nxt in visited:
                    continue
                if not self.is_walkable(*nxt):
                    continue
                if self.grid[nxt[0]][nxt[1]] in ('Q', 'C') and nxt != goal:
                    continue  # 排队位/充电位是死胡同,只有作为目的地才进入
                if blocked and nxt in blocked and nxt != goal:
                    continue  # 被其他机器人占着的格子,绕行
                visited.add(nxt)
                parent[nxt] = cur
                if nxt == goal:
                    path = [nxt]
                    while path[-1] != start:
                        path.append(parent[path[-1]])
                    path.reverse()
                    return path
                queue.append(nxt)
        return None


def build_default_floor(name, kind="raw"):
    """
    构建一个默认布局的楼层:中间两条主通道,四块货架区,
    左侧为入库口,右侧为出库口,底部为货梯接驳口和充电站。

    kind: 仅用于站点/物料前缀命名,不影响布局几何。
    """
    n_rows, n_cols = 13, 16   # 第 0~11 行为作业区,第 12 行为底部凹槽(充电位/排队位/货梯口)
    floor = Floor(name, n_rows, n_cols)

    # 四个货架区块,中间留出横向/纵向通道
    # 货架区块内部各留一条横向"货架内通道",保证每个库位至少有一个可通行的
    # 相邻格(最多两排深),机器人才够得着。上半区: 第1-2行货架 | 第3行通道 | 第4行货架;
    # 下半区: 第7行货架 | 第8行通道 | 第9-10行货架。
    for (c0, c1, tag) in [(1, 6, "A"), (9, 14, "B")]:
        floor.add_shelf_block(1, c0, 2, c1, prefix=f"{name}-{tag}")
        floor.add_shelf_block(4, c0, 4, c1, prefix=f"{name}-{tag}")
    for (c0, c1, tag) in [(1, 6, "C"), (9, 14, "D")]:
        floor.add_shelf_block(7, c0, 7, c1, prefix=f"{name}-{tag}")
        floor.add_shelf_block(9, c0, 10, c1, prefix=f"{name}-{tag}")

    floor.add_station("inbound", 0, 0, symbol='I')
    floor.add_station("outbound", 0, n_cols - 1, symbol='O')
    # 底部凹槽:先整排封墙,再开出 4 个充电位、4 个排队位和 1 个货梯口
    for c in range(n_cols):
        floor.grid[n_rows - 1][c] = 'X'
    lift_col = n_cols // 2
    floor.add_station("lift", n_rows - 1, lift_col, symbol='L')
    for c in (lift_col - 2, lift_col - 1, lift_col + 1, lift_col + 2):
        floor.add_lobby_slot(n_rows - 1, c)
    for c in (1, 2, 3, 4):
        floor.add_charge_slot(n_rows - 1, c)
    floor.stations["charge"] = floor.charge_slots[0]  # 兼容旧代码的单点引用

    return floor
