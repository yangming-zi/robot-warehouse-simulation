# -*- coding: utf-8 -*-
"""
低压电器全工厂制造仿真 —— 工站(Workstation)原型(不修改 simulation.py / robot.py /
warehouse.py)。设计见 docs/低压电器工厂制造仿真设计文档.md。

## 核心实体

Workstation:固定在网格某个可通行格上的加工设备。不是机器人,不占用机器人池,
按 tick 推进自己的加工进度(类似现有的货梯 `LiftGroup.step()`)。

  - buffer: 已经喂进去但还没攒够一整批的物料 {sku: qty}
  - 攒够 BOM 要求的量后开始一个加工周期(cycle_ticks 步),到时产出 output_qty 个
    output_sku,等待机器人取走("下料")。
  - 用 scrap_rate 决定产出里有多少算次品。

FactoryOrderSource:和 `orders.py`/`slotting.py` 里的订单源接口一致的
`maybe_generate(tick)` 任务源,负责:
  1. 周期性生成"补充原材料"任务(模拟外部原材料持续到货,入库到本层指定的暂存库位);
  2. 当工站还没攒够这一批所需的物料时,生成"上料"任务,从暂存库位搬到工站;
  3. 当工站有加工完成的产出在等待时,生成"下料"任务,把产出搬到另一个暂存库位。

上料任务必须按 SKU 精确查找库位(复用 `slotting.py` 里验证过的教训:仓库场景
"随机库位、不管 SKU 对不对"的旧做法,在工厂场景里会变成真实的生产差错),找不到
就跳过、下个检查周期重试,不会瞎抓一个库位充数。

## 调参记录(详见设计文档第 0 节)

- 上料任务重复生成的 bug:只要工站还缺料,每个检查周期都会再生成一个新的上料
  任务,不管前一个有没有执行完,导致队列被同一个缺口的重复请求挤爆。已修复:
  `feed_in_flight` 时间戳 + 超时自动解锁(见下方说明)。
- `cycle_ticks` 如果设得比物流往返时间还短,机器人根本喂不饱工站;上料一次多拿
  几批的量(`feed_batch_mult`)能缓解。

## 多工站公平性与拥堵(详见设计文档 0.1/0.2 节)

- `install_fair_scheduling`:多条产线共享同一个机器人池时,按"产出进度落后的
  产线任务排在前面处理"重排 `pending_tasks`,缓解某条产线被持续优先满足、
  另一条被饿着的问题。
- 工站之间摆位要分属不同的主通道行,同一条通道里挤多个工站会明显增加拥堵。

## 工站"占位不走"的 bug(详见设计文档 0.4 节,重要)

机器人把物料送到工站、变成空闲后,会原地停在工站所在的格子上——仓库引擎自己的
`_park_idle_robots` 只处理入库站('I')/出库站('O'),不认识"工站"这个新概念,
不会把空闲机器人挪开。工站格子被占住后,其他要给它上/下料的机器人永久走不到
跟前(`resolve_collisions` 把"不会挪动的机器人"所在格子当禁区),整条产线会
悄悄堵死且不会自己恢复。`clear_idle_robots_from_stations` 修复此问题。

## feed_in_flight 的"永久卡死"bug(详见设计文档"生产订单驱动"小节,重要)

最初 `feed_in_flight` 是个计数器,靠 `drop_fn` 正常送达时减一来清零。但如果
携带上料任务的机器人半路抛锚(没电),这个任务会被判定失败、货物不再回库,
`drop_fn` 永远不会被调用,计数器永久卡在非零值,导致该 SKU 以后再也不会生成
新的上料任务——整条产线悄悄冻结,且只有跑够长(数千步的生产订单压力测试)才
会暴露,1000 步量级的测试都没测出来。已修复:把计数器换成"最近一次生成的
tick",超过 `feed_timeout_ticks`(默认 150 步)还没收到正常送达就自动解锁,
不会永久卡死。
"""
from simulation import Task, Scheduler


class Workstation:
    """固定工站,按 tick 推进加工进度。"""

    def __init__(self, station_id, floor_id, pos, cycle_ticks, bom, output_sku,
                 output_qty=1, scrap_rate=0.0, rng=None):
        self.station_id = station_id
        self.floor_id = floor_id
        self.pos = pos
        self.cycle_ticks = cycle_ticks
        self.bom = dict(bom)             # {sku: qty_per_cycle}
        self.output_sku = output_sku
        self.output_qty = output_qty
        self.scrap_rate = scrap_rate
        self.rng = rng

        self.buffer = {}                 # 已上料但还没攒够一批的物料
        self.running = False
        self.remaining_ticks = 0
        self.ready_output = {}           # 加工完成、等待下料的产出 {sku: qty}

        # 统计,用于质量平衡校验
        self.cycles_completed = 0
        self.total_consumed = {}         # {sku: 累计消耗数量}
        self.total_produced = 0
        self.total_scrapped = 0

    def needed(self):
        """还缺多少物料才能凑够一批:{sku: 还差的数量}(只列缺口>0的)。"""
        return {sku: qty - self.buffer.get(sku, 0) for sku, qty in self.bom.items()
                if self.buffer.get(sku, 0) < qty}

    def feed(self, sku, qty):
        self.buffer[sku] = self.buffer.get(sku, 0) + qty
        self._maybe_start()

    def _maybe_start(self):
        if self.running:
            return
        if all(self.buffer.get(sku, 0) >= qty for sku, qty in self.bom.items()):
            for sku, qty in self.bom.items():
                self.buffer[sku] -= qty
                self.total_consumed[sku] = self.total_consumed.get(sku, 0) + qty
            self.running = True
            self.remaining_ticks = self.cycle_ticks

    def step(self):
        if not self.running:
            return
        self.remaining_ticks -= 1
        if self.remaining_ticks <= 0:
            self.running = False
            self.cycles_completed += 1
            good = self.output_qty
            scrapped = 0
            if self.scrap_rate > 0 and self.rng is not None:
                for _ in range(self.output_qty):
                    if self.rng.random() < self.scrap_rate:
                        scrapped += 1
                good = self.output_qty - scrapped
            self.total_produced += good
            self.total_scrapped += scrapped
            if good > 0:
                self.ready_output[self.output_sku] = self.ready_output.get(self.output_sku, 0) + good
            self._maybe_start()   # buffer 里如果已经又攒够下一批,立刻接着开工

    def take_output(self, qty=None):
        sku = self.output_sku
        have = self.ready_output.get(sku, 0)
        take = have if qty is None else min(qty, have)
        if take <= 0:
            return 0
        self.ready_output[sku] = have - take
        return take


def _find_loc_with_sku(floor, sku, min_qty=1):
    best = None
    for loc in floor.locations.values():
        have = loc.items.count(sku)
        if have >= min_qty and (best is None or have > best[0]):
            best = (have, loc)
    return best[1] if best else None


class FactoryOrderSource:
    """
    给单个工站供料/收料的任务源。building/floor 用现有的仓库网格(货架格当暂存库位),
    station 是一个 Workstation 实例。

    raw_sku / raw_inbound_rate: 模拟外部原材料持续到货,按概率在每个 tick 生成一次
                                "原材料入库"任务,落到本层随机空库位。
    feed_check_interval: 多少步检查一次工站是否缺料、要不要生成上料任务。
    feed_batch_mult: 每次上料任务实际去拿的量 = 缺口 × 这个倍数(默认 3)。
    feed_timeout_ticks: 一次上料"占着"的最长时间(默认 150 步)。正常送达会在
                        drop_fn 里立刻解锁;如果携带任务的机器人半路抛锚导致
                        任务永久丢失,超过这个时长也会自动解锁,不会永久卡死
                        (见本文件顶部说明)。
    """

    def __init__(self, building, floor_id, station, rng,
                 raw_inbound_rate=0.03, feed_check_interval=3, output_storage_rate=0.5,
                 feed_batch_mult=3, feed_timeout_ticks=150):
        self.building = building
        self.floor_id = floor_id
        self.station = station
        self.rng = rng
        self.raw_inbound_rate = raw_inbound_rate
        self.feed_check_interval = feed_check_interval
        self.output_storage_rate = output_storage_rate
        self.feed_batch_mult = feed_batch_mult
        self.feed_timeout_ticks = feed_timeout_ticks
        self.inbound_total = 0
        self.feed_in_flight = {}   # sku -> 最近一次生成上料任务时的 tick(不是计数!)

    def _floor(self):
        return self.building.floors[self.floor_id]

    def _access_cells(self):
        """
        工站的"接驳格"——不止用 station.pos 这一个点,还包括它左右相邻的可通行格
        (如果存在)。背景(见设计文档 0.8/0.9 节):机器人数一多,大家都挤着去
        同一个格子上/下料,这个格子本身的排他占用就成了拥堵源头。给每个工站多开
        1~2 个等效接驳点,上料/下料任务随机落在其中一个,从统计上把排队分散开,
        不需要新增"可多机器人共用"的格子类型(那需要改 simulation.py 的碰撞判定)。

        注:0.9 节的受控实验没有测出这个改动本身的统计显著收益,保留它是因为
        无害,不代表它是"已验证的拥堵修复"。
        """
        floor = self._floor()
        row, col = self.station.pos
        # 防御性修复(见设计文档"坐标选错导致喂料任务卡死"的发现):如果
        # station.pos 本身不是可通行格(比如布局变了、或者坐标选的时候没核实
        # 清楚落在了货架/墙体上),决不能把它当候选格子——否则这个任务的寻路
        # 会失败,陷入"占着 feed_in_flight 锁直到超时"的死等,外部完全看不出来
        # 哪里错了,表现上只是产量异常低。
        cands = [self.station.pos] if floor.is_walkable(*self.station.pos) else []
        for dc in (-1, 1):
            cell = (row, col + dc)
            if floor.is_walkable(*cell) and floor.grid[cell[0]][cell[1]] not in ("Q", "C"):
                cands.append(cell)
        return cands

    def _make_raw_inbound_task(self, tick):
        floor = self._floor()
        loc = floor.random_empty_location(self.rng)
        if loc is None:
            return None
        drop_cells = floor.neighbors_of_shelf(loc.row, loc.col)
        if not drop_cells:
            return None
        drop_cell = self.rng.choice(drop_cells)
        pickup_cell = floor.stations["inbound"]
        sku = list(self.station.bom.keys())[0]   # 原型只有一种投入物料,直接取 BOM 的第一个
        qty = self.rng.randint(2, 4)

        def pickup_fn(q, sku=sku):
            return [sku] * q

        def drop_fn(items, loc=loc):
            loc.put(items[0] if items else sku, qty=len(items))

        self.inbound_total += 1
        return Task("inbound_putaway", self.floor_id, pickup_cell, self.floor_id, drop_cell,
                     pickup_fn, drop_fn, qty=qty, sku=sku, created_tick=tick,
                     pickup_level=1, drop_level=loc.level)

    def _make_feed_task(self, sku, want_qty, tick):
        floor = self._floor()
        loc = _find_loc_with_sku(floor, sku, min_qty=1)
        if loc is None:
            return None
        have = loc.items.count(sku)
        take_qty = min(want_qty, have)
        access_cells = self._access_cells()
        if not access_cells:
            return None   # 工站所有接驳格都不可走(布局问题),这个检查周期先跳过
        station_cell = self.rng.choice(access_cells)
        pickup_cells = floor.neighbors_of_shelf(loc.row, loc.col)
        if not pickup_cells:
            return None
        pickup_cell = self.rng.choice(pickup_cells)

        def pickup_fn(q, loc=loc, sku=sku):
            got = []
            for _ in range(q):
                if sku in loc.items:
                    loc.items.remove(sku)
                    got.append(sku)
            return got

        def drop_fn(items, station=self.station, sku=sku, src=self):
            src.feed_in_flight.pop(sku, None)   # 正常送达,立刻解锁,不用等超时
            if items:
                station.feed(sku, len(items))

        return Task("inbound_putaway", self.floor_id, pickup_cell, self.floor_id, station_cell,
                     pickup_fn, drop_fn, qty=take_qty, sku=sku, created_tick=tick,
                     pickup_level=loc.level, drop_level=1)

    def _make_collect_task(self, tick):
        floor = self._floor()
        have = self.station.ready_output.get(self.station.output_sku, 0)
        if have <= 0:
            return None
        drop_loc = floor.random_empty_location(self.rng)
        if drop_loc is None:
            return None
        drop_cells = floor.neighbors_of_shelf(drop_loc.row, drop_loc.col)
        if not drop_cells:
            return None
        drop_cell = self.rng.choice(drop_cells)
        access_cells = self._access_cells()
        if not access_cells:
            return None   # 工站所有接驳格都不可走(布局问题),这个检查周期先跳过
        station_cell = self.rng.choice(access_cells)
        sku = self.station.output_sku
        qty = have

        def pickup_fn(q, station=self.station):
            return [station.output_sku] * station.take_output(q)

        def drop_fn(items, loc=drop_loc, sku=sku):
            if items:
                loc.put(sku, qty=len(items))

        return Task("outbound_pick", self.floor_id, station_cell, self.floor_id, drop_cell,
                     pickup_fn, drop_fn, qty=qty, sku=sku, created_tick=tick,
                     pickup_level=1, drop_level=drop_loc.level)

    def maybe_generate(self, tick):
        tasks = []
        if self.rng.random() < self.raw_inbound_rate:
            t = self._make_raw_inbound_task(tick)
            if t:
                tasks.append(t)
        if tick % self.feed_check_interval == 0:
            needed = self.station.needed()
            for sku, qty in needed.items():
                last_created = self.feed_in_flight.get(sku)
                if last_created is not None and tick - last_created < self.feed_timeout_ticks:
                    continue   # 已经有一个上料任务在路上了,不重复生成,避免挤占调度队列
                # 超过 feed_timeout_ticks 还没解锁(正常送达会在 drop_fn 里立刻清掉),
                # 说明上一个任务大概率已经在路上丢失了(比如携带它的机器人半路抛锚、
                # 货物被判定失败不再回库),这里超时后自动解锁、允许重新生成,不会
                # 永久卡死。
                t = self._make_feed_task(sku, qty * self.feed_batch_mult, tick)
                if t:
                    tasks.append(t)
                    self.feed_in_flight[sku] = tick
            if self.station.ready_output and self.rng.random() < self.output_storage_rate:
                t = self._make_collect_task(tick)
                if t:
                    tasks.append(t)
        return tasks


def station_access_cells(floor, pos):
    """
    和 `FactoryOrderSource._access_cells` 用的是同一套规则,独立暴露出来供调用方
    算 `clear_idle_robots_from_stations` 需要保护的格子集合(现在工站不止占用
    `pos` 一个点,左右接驳格也要一起算进"不能让空闲机器人占着"的范围)。
    """
    row, col = pos
    cands = [pos]
    for dc in (-1, 1):
        cell = (row, col + dc)
        if floor.is_walkable(*cell) and floor.grid[cell[0]][cell[1]] not in ("Q", "C"):
            cands.append(cell)
    return cands


class CombinedOrderSource:
    """
    把多个任务源(比如冲压车间 + 注塑车间各自的 FactoryOrderSource)合并成一个,
    满足 `extra_task_source` 只能是单个对象、调用一次 `maybe_generate(tick)` 的接口。
    各个子源用各自的 SKU 找料,互不干扰,不需要额外协调。
    """

    def __init__(self, sources):
        self.sources = list(sources)

    def maybe_generate(self, tick):
        tasks = []
        for s in self.sources:
            tasks.extend(s.maybe_generate(tick))
        return tasks


def install_fair_scheduling(sku_to_group, progress_fn):
    """
    多条产线共享同一个机器人池时,`Scheduler.assign` 本身不区分任务属于哪条产线,
    只贪心挑"预估耗时最小"的机器人/任务组合——如果某条产线这一刻的任务恰好离机器人
    更近,会持续被优先满足,另一条产线被饿着(见设计文档 0.1 节的发现)。

    这里按"产出进度落后的产线,任务排在前面处理"重新排一下 `pending_tasks` 的顺序,
    再调用原来的 `Scheduler.assign`——排在前面的任务会先挑到最合适的机器人,从而让
    落后的产线优先拿到资源,不改动 `Scheduler.assign` 本身的择优逻辑。

    sku_to_group: {sku: 产线分组名},只有 feed/collect 任务的 sku 需要能映射到分组;
                  映射不到的任务(比如仓库场景的普通入库/出库)按最高优先级处理,
                  不受影响。
    progress_fn: () -> {分组名: 进度值(比如 cycles_completed)},每次调度前实时取一次。

    返回原来的 `Scheduler.assign`,调用方应在测试结束后用 `restore_scheduling` 还原,
    因为这是对类方法的全局替换,会影响所有使用 `Scheduler` 的仿真实例。
    """
    orig = Scheduler.assign

    def patched(pending_tasks, robots, building, min_battery_to_work=20.0,
               energy_reserve=8.0, energy_starved=None):
        progress = progress_fn()

        def sort_key(t):
            g = sku_to_group.get(t.sku)
            return progress.get(g, 0) if g is not None else -1
        ordered = sorted(pending_tasks, key=sort_key)
        return orig(ordered, robots, building, min_battery_to_work=min_battery_to_work,
                    energy_reserve=energy_reserve, energy_starved=energy_starved)
    Scheduler.assign = staticmethod(patched)
    return orig


def restore_scheduling(orig):
    Scheduler.assign = staticmethod(orig)


def clear_idle_robots_from_stations(sim, station_positions_by_floor):
    """
    把"闲置在工站格子上不走开"的机器人挪开(不修改 simulation.py)。

    发现经过:机器人把物料送到工站、变成空闲后,会原地停在工站所在的格子上——
    仓库引擎本身的 `_park_idle_robots` 只处理入库站('I')/出库站('O'),不知道
    "工站"这个新概念,所以空闲机器人会一直占着工站的格子。下一个要给这个工站
    上/下料的机器人因此永久走不到工站跟前,整条产线会被堵死且不会自己恢复
    (`resolve_collisions` 把"不会挪动的机器人"所在格子当禁区,工站格子被占住后
    谁都进不去)。

    第一版实现让所有要挪开的机器人统一走向同一个默认待命点,机器人一多就会互相
    抢占那一个格子、在路上重新堵死(实测 10 台以上必现)。改成和引擎自己的
    `_park_idle_robots` 一样的做法:扫描本层中部两行的空通道格,每个机器人就近
    挑一个**没被别的机器人占用**的格子,在同一个 tick 内登记"已分配",避免多台
    机器人涌向同一个目标。

    station_positions_by_floor: {floor_id: {(row,col), ...}} 本层所有工站占用的格子。
    每个 tick 在 `sim.step()` 之后调用一次。
    """
    from robot import RobotState
    from collections import deque as _dq

    occupied_by_floor = {}
    for r in sim.robots:
        occupied_by_floor.setdefault(r.floor_id, set()).add(r.pos)

    for r in sim.robots:
        if r.state != RobotState.IDLE:
            continue
        occupied_stations = station_positions_by_floor.get(r.floor_id)
        if not occupied_stations or r.pos not in occupied_stations:
            continue
        floor = sim.building.floors[r.floor_id]
        mid = floor.n_rows // 2
        taken = occupied_by_floor[r.floor_id]
        cands = [(row, c) for row in (mid - 1, mid) for c in range(floor.n_cols)
                 if floor.grid[row][c] == "." and (row, c) not in taken]
        if not cands:
            continue
        target = min(cands, key=lambda c: abs(c[0] - r.pos[0]) + abs(c[1] - r.pos[1]))
        path = floor.bfs_path(r.pos, target)
        if not path or len(path) < 2:
            continue
        taken.add(target)
        r.plan = _dq([{"type": "walk", "path": path}])
        r.task = None
        r._advance_plan()


class RelayOrderSource:
    """
    跨楼层转运任务源(支撑"真正的多楼层厂房"布局,见设计文档"多楼层厂房"小节):
    工站产出留在本层货架(由该工站自己的 FactoryOrderSource 的"下料"任务搬
    过去),这个任务源负责定期检查源楼层有没有这个 SKU 的库存,有就生成一个
    跨层转运任务(复用仓库场景 `inter_floor_transfer` 的同款机制:乘货梯、
    楼层间移动,`Building.build_plan` 已经原生支持 pickup_floor != drop_floor
    的任务,不需要额外写乘梯代码)搬到目标楼层的空库位。目标楼层工站自己的
    FactoryOrderSource 再按正常"上料"流程去库位取货,两段互不干扰。

    不判断目标楼层"是否真的缺货"就转运,道理和原材料持续到货一致:只要源头有
    存货就搬一部分过去,由目标楼层在本地库存里按需取用。
    """

    def __init__(self, building, from_floor, to_floor, sku, rng,
                 check_interval=3, batch_qty=4, timeout_ticks=150):
        self.building = building
        self.from_floor = from_floor
        self.to_floor = to_floor
        self.sku = sku
        self.rng = rng
        self.check_interval = check_interval
        self.batch_qty = batch_qty
        self.timeout_ticks = timeout_ticks
        self.in_flight_tick = None

    def maybe_generate(self, tick):
        if tick % self.check_interval != 0:
            return []
        if self.in_flight_tick is not None and tick - self.in_flight_tick < self.timeout_ticks:
            return []
        from_floor = self.building.floors[self.from_floor]
        to_floor = self.building.floors[self.to_floor]
        loc = _find_loc_with_sku(from_floor, self.sku, min_qty=1)
        if loc is None:
            return []
        have = loc.items.count(self.sku)
        take_qty = min(self.batch_qty, have)
        pickup_cells = from_floor.neighbors_of_shelf(loc.row, loc.col)
        if not pickup_cells:
            return []
        pickup_cell = self.rng.choice(pickup_cells)
        drop_loc = to_floor.random_empty_location(self.rng)
        if drop_loc is None:
            return []
        drop_cells = to_floor.neighbors_of_shelf(drop_loc.row, drop_loc.col)
        if not drop_cells:
            return []
        drop_cell = self.rng.choice(drop_cells)
        sku = self.sku

        def pickup_fn(q, loc=loc, sku=sku):
            got = []
            for _ in range(q):
                if sku in loc.items:
                    loc.items.remove(sku)
                    got.append(sku)
            return got

        def drop_fn(items, loc=drop_loc, sku=sku, src=self):
            src.in_flight_tick = None
            if items:
                loc.put(sku, qty=len(items))

        self.in_flight_tick = tick
        task = Task("inter_floor_transfer", self.from_floor, pickup_cell, self.to_floor, drop_cell,
                    pickup_fn, drop_fn, qty=take_qty, sku=sku, created_tick=tick,
                    pickup_level=loc.level, drop_level=drop_loc.level)
        return [task]


class RawMaterialInboundSource:
    """
    原材料仓库楼专用的任务源:模拟外部供应商持续送货到仓库楼,不依赖任何具体
    工站(和 `FactoryOrderSource._make_raw_inbound_task` 的逻辑一样,只是那个
    版本绑定在某个工站的 BOM 上,这里独立出来给"原材料仓库楼"这种本身不加工、
    只囤货的建筑使用)。

    每个 tick 按 `rate` 概率为 `skus` 里随机一种原材料生成一次入库任务,落到
    本层随机空库位。原材料仓库楼自己的机器人池负责把货上架;上架之后由
    `InterBuildingRelay` 负责转运到消耗这些原材料的车间楼。
    """

    def __init__(self, building, floor_id, skus, rng, rate=0.05):
        self.building = building
        self.floor_id = floor_id
        self.skus = list(skus)
        self.rng = rng
        self.rate = rate

    def maybe_generate(self, tick):
        if self.rng.random() >= self.rate:
            return []
        floor = self.building.floors[self.floor_id]
        loc = floor.random_empty_location(self.rng)
        if loc is None:
            return []
        drop_cells = floor.neighbors_of_shelf(loc.row, loc.col)
        if not drop_cells:
            return []
        drop_cell = self.rng.choice(drop_cells)
        pickup_cell = floor.stations["inbound"]
        sku = self.rng.choice(self.skus)
        qty = self.rng.randint(3, 6)

        def pickup_fn(q, sku=sku):
            return [sku] * q

        def drop_fn(items, loc=loc):
            if items:
                loc.put(items[0], qty=len(items))

        return [Task("inbound_putaway", self.floor_id, pickup_cell, self.floor_id, drop_cell,
                     pickup_fn, drop_fn, qty=qty, sku=sku, created_tick=tick,
                     pickup_level=1, drop_level=loc.level)]


class InterBuildingRelay:
    """
    跨建筑物流转运(厂内物流车/叉车,不建模室外道路和车辆路径规划):把源建筑楼
    某层的某个 SKU 产出,运到目标建筑楼的指定楼层。分两段:

      1) 源建筑内部:一个机器人(源建筑自己的机器人池)把货从存放位搬到源建筑
         的"发货口"(复用 Task 机制,和普通上/下料任务一样会真实占用机器人、
         真实走路线、可能遇到碰撞绕行——这一段是完全真实仿真的)。
      2) 到达目标建筑:固定 transit_ticks 之后,直接把货"摆上"目标建筑楼层的
         一个空库位(和原材料到货的抽象方式一致——原材料到货本来就不建模
         "外部运输车开过来"这一段,货物到货即视为已经摆上暂存位,交给目标
         建筑自己的机器人池按正常流程使用。这个引擎没有室外道路网格,楼间
         运输若要做成机器人真的开出楼外走室外路径,需要新增一整层室外场地
         寻路模型,这次没有做,如实记录为简化,不是偷工减料)。

    每栋建筑有自己独立的 `WarehouseBuildingSimulation` 和机器人池,互不共享;
    这个类是唯一跨两栋建筑的粘合点,注册为源建筑那个 sim 的 extra_task_source
    之一即可(目标建筑完全不需要知道这个转运的存在)。
    """

    def __init__(self, from_building, from_floor, dock_cell, to_building, to_floor, sku, rng,
                 transit_ticks=40, check_interval=5, batch_qty=4, timeout_ticks=200, max_in_flight=3):
        self.from_building = from_building
        self.from_floor = from_floor
        self.dock_cell = dock_cell
        self.to_building = to_building
        self.to_floor = to_floor
        self.sku = sku
        self.rng = rng
        self.transit_ticks = transit_ticks
        self.check_interval = check_interval
        self.batch_qty = batch_qty
        self.timeout_ticks = timeout_ticks
        self.max_in_flight = max_in_flight   # 同时允许几趟"车"在路上(含还没出发的装车任务),不是只能一趟
        self.in_transit = []        # [(release_tick, qty), ...] 还在"路上"的批次
        self.shipping_ticks = []    # 还在源建筑内部运输(装车)途中的任务创建时间列表

    def maybe_generate(self, tick):
        tasks = []

        # 到达检查:每个 tick 都要看看有没有运输到期、该卸货的批次
        arrived_qty = 0
        still_in_transit = []
        for release_tick, qty in self.in_transit:
            if tick >= release_tick:
                arrived_qty += qty
            else:
                still_in_transit.append((release_tick, qty))
        self.in_transit = still_in_transit
        if arrived_qty > 0:
            to_floor = self.to_building.floors[self.to_floor]
            loc = to_floor.random_empty_location(self.rng)
            if loc is not None:
                loc.put(self.sku, qty=arrived_qty)
            else:
                self.in_transit.append((tick, arrived_qty))   # 没空库位,下个 tick 再试

        # 发货检查:周期性看源建筑有没有货可以装车(装车本身是源建筑内部的真实机器人任务)。
        # 允许同时有最多 max_in_flight 趟"车"在路上(含还没出发、正在装车的),不是
        # 只能一趟接一趟地跑——真实工厂的厂内物流通常不止一台叉车/牵引车。
        self.shipping_ticks = [t0 for t0 in self.shipping_ticks if tick - t0 < self.timeout_ticks]
        if tick % self.check_interval == 0 and len(self.shipping_ticks) < self.max_in_flight:
            from_floor = self.from_building.floors[self.from_floor]
            loc = _find_loc_with_sku(from_floor, self.sku, min_qty=1)
            if loc is not None:
                have = loc.items.count(self.sku)
                take_qty = min(self.batch_qty, have)
                pickup_cells = from_floor.neighbors_of_shelf(loc.row, loc.col)
                if pickup_cells:
                    pickup_cell = self.rng.choice(pickup_cells)
                    sku = self.sku

                    def pickup_fn(q, loc=loc, sku=sku):
                        got = []
                        for _ in range(q):
                            if sku in loc.items:
                                loc.items.remove(sku)
                                got.append(sku)
                        return got

                    def drop_fn(items, src=self, created_at=tick):
                        if created_at in src.shipping_ticks:
                            src.shipping_ticks.remove(created_at)
                        if items:
                            src.in_transit.append((created_at + src.transit_ticks, len(items)))

                    self.shipping_ticks.append(tick)
                    task = Task("outbound_pick", self.from_floor, pickup_cell, self.from_floor,
                                self.dock_cell, pickup_fn, drop_fn, qty=take_qty, sku=sku,
                                created_tick=tick, pickup_level=loc.level, drop_level=1)
                    tasks.append(task)
        return tasks



class ShipmentOrderSource:
    """
    成品仓库楼"拣货→出库质检→发货"任务源(订单全流程方案新增,不是装饰性的
    抽象——这是真实的机器人搬运任务,复用 Task 机制)。

    流程:
      1) 从成品仓库楼货架上拣一批"已包装成品"(BREAKER-PACKED),搬到出库质检
         工站(复用 Workstation 机制,新建一个 OUTBOUND-QC-1 工站实例,cycle_ticks
         很短、scrap_rate 很低,模拟发货前的最后抽检)。
      2) 质检通过的,再生成一个"搬到出库口('O'格子)→发货(从仿真世界移除)"
         的任务,移除时调用 on_shipped 回调,记录发货数量和时间,供
         `sales_order.OrderBacklog`/`SalesOrder` 更新订单状态用。

    这个类自己不知道"订单"的存在,只管"仓库里有成品就往外送"——订单层面的
    FIFO 占位记账在外部编排脚本(order_lifecycle_demo.py)里做,这里只负责
    真实的物理搬运和质检。
    """

    def __init__(self, building, floor_id, qc_station, rng,
                 dock_cell, check_interval=3, batch_qty=4, on_shipped=None):
        self.building = building
        self.floor_id = floor_id
        self.qc_station = qc_station
        self.rng = rng
        self.dock_cell = dock_cell
        self.check_interval = check_interval
        self.batch_qty = batch_qty
        self.on_shipped = on_shipped   # callable(qty, tick) -> None,发货时回调
        self.feed_in_flight = None     # 最近一次生成"拣货喂质检"任务的 tick,防重复
        self.feed_timeout_ticks = 150
        self.ship_in_flight = None     # 最近一次生成"质检合格品发货"任务的 tick
        self.ship_timeout_ticks = 150

    def _floor(self):
        return self.building.floors[self.floor_id]

    def maybe_generate(self, tick):
        tasks = []
        if tick % self.check_interval != 0:
            return tasks

        # 1) 拣货喂质检工站
        last_feed = self.feed_in_flight
        if last_feed is None or tick - last_feed >= self.feed_timeout_ticks:
            needed = self.qc_station.needed()
            want = needed.get("BREAKER-PACKED")
            if want:
                floor = self._floor()
                loc = _find_loc_with_sku(floor, "BREAKER-PACKED", min_qty=1)
                if loc is not None:
                    have = loc.items.count("BREAKER-PACKED")
                    take_qty = min(want * self.batch_qty, have)
                    pickup_cells = floor.neighbors_of_shelf(loc.row, loc.col)
                    station_cells = station_access_cells(floor, self.qc_station.pos)
                    if pickup_cells and station_cells:
                        pickup_cell = self.rng.choice(pickup_cells)
                        station_cell = self.rng.choice(station_cells)
                        sku = "BREAKER-PACKED"

                        def pickup_fn(q, loc=loc, sku=sku):
                            got = []
                            for _ in range(q):
                                if sku in loc.items:
                                    loc.items.remove(sku)
                                    got.append(sku)
                            return got

                        def drop_fn(items, station=self.qc_station, src=self, sku=sku):
                            src.feed_in_flight = None
                            if items:
                                station.feed(sku, len(items))

                        self.feed_in_flight = tick
                        tasks.append(Task("inbound_putaway", self.floor_id, pickup_cell, self.floor_id, station_cell,
                                          pickup_fn, drop_fn, qty=take_qty, sku=sku, created_tick=tick,
                                          pickup_level=loc.level, drop_level=1))

        # 2) 质检合格品搬到出库口发货
        last_ship = self.ship_in_flight
        have_ok = self.qc_station.ready_output.get(self.qc_station.output_sku, 0)
        if have_ok > 0 and (last_ship is None or tick - last_ship >= self.ship_timeout_ticks):
            floor = self._floor()
            station_cells = station_access_cells(floor, self.qc_station.pos)
            if station_cells:
                station_cell = self.rng.choice(station_cells)
                sku = self.qc_station.output_sku
                qty = have_ok

                def pickup_fn(q, station=self.qc_station):
                    return [station.output_sku] * station.take_output(q)

                def drop_fn(items, src=self, created_at=tick):
                    src.ship_in_flight = None
                    if items and src.on_shipped:
                        src.on_shipped(len(items), created_at)

                self.ship_in_flight = tick
                tasks.append(Task("outbound_pick", self.floor_id, station_cell, self.floor_id, self.dock_cell,
                                  pickup_fn, drop_fn, qty=qty, sku=sku, created_tick=tick,
                                  pickup_level=1, drop_level=1))
        return tasks
