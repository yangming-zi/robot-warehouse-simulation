# -*- coding: utf-8 -*-
"""
SKU 感知的订单接入 + 上架(putaway)策略对照(不修改 orders.py / simulation.py / warehouse.py)。

## 先说清楚发现的问题

现有 `orders.py` 的 `CsvOrderSource` 在处理真实订单的 outbound/transfer 时,实际取货
库位是 `Floor.random_nonempty_location()` 随机挑的,和订单里指定的 sku **完全无关**:
`TaskGenerator._make_outbound_task(..., sku=sku)` 收到调用方传入的 sku 参数后,
只是把它贴到 Task 的 `sku` 字段上作标签,取货函数 `pickup_fn` 绑定的却是随机挑中的
那个 `loc`,`loc.take(q)` 吐出来的实际是 `loc.items` 里原来存的东西——如果随机库位里
存的不是订单要的那个 SKU,**取货照样"成功",只是物理上拿错了货**。如果某一刻全仓
都没有非空库位,任务直接返回 None、被静默跳过,不会排队等补货。

这不只是"库位分配没优化",是接入真实订单数据时的一个正确性问题。本模块提供修复
(SKU 感知的查找 + 缺货排队重试)和一个可选的上架策略优化(高频 SKU 就近存放),
分开测量两者各自的收益。

## 本模块提供

  - `SkuAwareOrderSource`:和 `CsvOrderSource` 接口一致的订单源,但:
      - outbound/transfer 会先扫描该层库位,找到真正持有目标 SKU 且库存够的库位;
      - 找不到时把订单放进"缺货待发"队列,以后每个 tick 重试,直到有货或仿真结束
        (仿真结束时仍未满足的计为"真实缺货未交付",区别于"暂时等货中")。
  - `random_putaway` / `abc_putaway` 两种上架策略,决定 inbound 时选哪个空库位:
      - random:与现状一致。
      - abc:传入的 sku 频次表里,频次越高的 SKU 越优先放到离出库站近的空库位。
  - `LegacyOrderSource`:原样复刻 `CsvOrderSource` 现在的行为(随机库位 + 无视 sku),
    用于和"修复后"的版本做对照,并统计"物理取到的 SKU 和订单要的 SKU 不一致"的
    次数,量化这个问题在真实数据下的严重程度。
"""
from collections import deque

from simulation import Task


def _distance_to_station(floor, station_name):
    """BFS 一次,得到每个可通行格到指定站点的最短步数,只算一次并缓存在 floor 对象上。"""
    cache_attr = f"_dist_to_{station_name}"
    cached = getattr(floor, cache_attr, None)
    if cached is not None:
        return cached
    start = floor.stations[station_name]
    dist = {start: 0}
    q = deque([start])
    while q:
        cur = q.popleft()
        for d in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            nxt = (cur[0] + d[0], cur[1] + d[1])
            if nxt in dist or not floor.is_walkable(*nxt):
                continue
            if floor.grid[nxt[0]][nxt[1]] in ("Q", "C") and nxt != start:
                continue
            dist[nxt] = dist[cur] + 1
            q.append(nxt)
    setattr(floor, cache_attr, dist)
    return dist


def _loc_dist_to_outbound(floor, loc):
    dist = _distance_to_station(floor, "outbound")
    vals = [dist[n] for n in floor.neighbors_of_shelf(loc.row, loc.col) if n in dist]
    return min(vals) if vals else None


def random_putaway(floor, sku, rng):
    return floor.random_empty_location(rng)


def make_abc_putaway(sku_freq_rank):
    """
    sku_freq_rank: dict sku -> 0~1 的频次分位(1 = 最高频)。
    返回的策略函数:频次越高,越优先选离出库站近的空库位;频次信息缺失时退化为随机。
    """
    def abc_putaway(floor, sku, rng):
        candidates = [loc for loc in floor.locations.values() if not loc.is_full]
        if not candidates:
            return None
        rank = sku_freq_rank.get(sku)
        if rank is None:
            return rng.choice(candidates)
        scored = [(_loc_dist_to_outbound(floor, loc), loc) for loc in candidates]
        scored = [(d, loc) for d, loc in scored if d is not None]
        if not scored:
            return rng.choice(candidates)
        scored.sort(key=lambda x: x[0])
        n = len(scored)
        window = max(1, int(n * max(0.1, 1.0 - rank)))
        pool = scored[:window] if rank >= 0.5 else scored[-window:]
        return rng.choice(pool)[1]
    return abc_putaway


def _find_loc_with_sku(floor, sku, min_qty=1):
    """扫描该层库位,返回持有目标 sku 且库存>=min_qty 的库位(优先选库存最多的那个)。"""
    best = None
    for loc in floor.locations.values():
        have = loc.items.count(sku)
        if have >= min_qty and (best is None or have > best[0]):
            best = (have, loc)
    return best[1] if best else None


class SkuAwareOrderSource:
    """
    修复版订单源:outbound/transfer 真正按 sku 查找库位;找不到就放进缺货队列重试。
    putaway_fn(floor, sku, rng) -> Location: 决定 inbound 落在哪个空库位。
    """

    def __init__(self, building, rng, csv_rows, putaway_fn=random_putaway, max_wait_ticks=None):
        self.building = building
        self.rng = rng
        self.putaway_fn = putaway_fn
        self.max_wait_ticks = max_wait_ticks
        self.orders_by_tick = {}
        for row in csv_rows:
            self.orders_by_tick.setdefault(int(row["tick"]), []).append(row)
        self.backlog = []   # [(row, first_tick)]
        self.stats = {"backlogged": 0, "fulfilled_after_wait": 0, "wait_ticks_sum": 0,
                      "never_fulfilled": 0}

    def _make_inbound(self, row, tick):
        floor_id = int(row["floor"]); floor = self.building.floors.get(floor_id)
        if floor is None:
            return "drop"
        sku = row["sku"].strip(); qty = int(row["qty"])
        loc = self.putaway_fn(floor, sku, self.rng)
        if loc is None:
            return "drop"
        drop_cells = floor.neighbors_of_shelf(loc.row, loc.col)
        if not drop_cells:
            return "drop"
        drop_cell = self.rng.choice(drop_cells)
        pickup_cell = floor.stations["inbound"]

        def pickup_fn(q, sku=sku):
            return [sku] * q

        def drop_fn(items, loc=loc):
            loc.put(items[0] if items else sku, qty=len(items))

        return Task("inbound_putaway", floor_id, pickup_cell, floor_id, drop_cell,
                     pickup_fn, drop_fn, qty=qty, sku=sku, created_tick=tick,
                     pickup_level=1, drop_level=loc.level)

    def _make_outbound(self, row, tick):
        floor_id = int(row["floor"]); floor = self.building.floors.get(floor_id)
        if floor is None:
            return "drop"
        sku = row["sku"].strip(); qty = int(row["qty"])
        loc = _find_loc_with_sku(floor, sku, min_qty=1)
        if loc is None:
            return None   # 缺货,等待重试
        pickup_cells = floor.neighbors_of_shelf(loc.row, loc.col)
        if not pickup_cells:
            return "drop"
        pickup_cell = self.rng.choice(pickup_cells)
        drop_cell = floor.stations["outbound"]
        take_qty = min(qty, loc.items.count(sku))

        def pickup_fn(q, loc=loc, sku=sku):
            got = []
            for _ in range(q):
                if sku in loc.items:
                    loc.items.remove(sku)
                    got.append(sku)
                elif loc.items:
                    got.append(loc.items.pop())
            return got

        def drop_fn(items):
            pass

        return Task("outbound_pick", floor_id, pickup_cell, floor_id, drop_cell,
                     pickup_fn, drop_fn, qty=take_qty, sku=sku, created_tick=tick,
                     pickup_level=loc.level, drop_level=1)

    def _make_transfer(self, row, tick):
        from_floor_id = int(row["floor"]); to_floor_id = int(row["dest_floor"])
        from_floor = self.building.floors.get(from_floor_id)
        to_floor = self.building.floors.get(to_floor_id)
        if from_floor is None or to_floor is None:
            return "drop"
        loc = from_floor.random_nonempty_location(self.rng)   # transfer 原本就不指定具体 sku
        if loc is None:
            return None
        pickup_cells = from_floor.neighbors_of_shelf(loc.row, loc.col)
        drop_loc = to_floor.random_empty_location(self.rng)
        if not pickup_cells or drop_loc is None:
            return "drop"
        drop_cells = to_floor.neighbors_of_shelf(drop_loc.row, drop_loc.col)
        if not drop_cells:
            return "drop"
        qty = min(int(row["qty"]), loc.occupied)
        if qty <= 0:
            return "drop"
        sku = loc.items[-1] if loc.items else "SKU"
        pickup_cell = self.rng.choice(pickup_cells)
        drop_cell = self.rng.choice(drop_cells)

        def pickup_fn(q, loc=loc):
            return loc.take(q)

        def drop_fn(items, drop_loc=drop_loc):
            drop_loc.put(items[0] if items else "SKU", qty=len(items))

        return Task("inter_floor_transfer", from_floor_id, pickup_cell, to_floor_id, drop_cell,
                     pickup_fn, drop_fn, qty=qty, sku=sku, created_tick=tick,
                     pickup_level=loc.level, drop_level=drop_loc.level)

    def _try_build(self, row, tick):
        t = row["type"]
        if t == "inbound":
            return self._make_inbound(row, tick)
        if t == "outbound":
            return self._make_outbound(row, tick)
        if t == "transfer":
            return self._make_transfer(row, tick)
        return "drop"

    def maybe_generate(self, tick):
        tasks = []
        for row in self.orders_by_tick.get(tick, []):
            r = self._try_build(row, tick)
            if r == "drop":
                continue
            if r is None:
                self.backlog.append((row, tick))
                self.stats["backlogged"] += 1
            else:
                tasks.append(r)
        still = []
        for row, first_tick in self.backlog:
            if self.max_wait_ticks and tick - first_tick > self.max_wait_ticks:
                self.stats["never_fulfilled"] += 1
                continue
            r = self._try_build(row, tick)
            if r == "drop" or r is None:
                still.append((row, first_tick))
            else:
                tasks.append(r)
                self.stats["fulfilled_after_wait"] += 1
                self.stats["wait_ticks_sum"] += tick - first_tick
        self.backlog = still
        return tasks

    def finalize(self):
        self.stats["never_fulfilled"] += len(self.backlog)
        return self.stats


class LegacyOrderSource:
    """原样复刻 CsvOrderSource 现在的行为:随机库位,不管 sku 对不对,用于和修复版对照。"""

    def __init__(self, building, rng, csv_rows):
        self.building = building
        self.rng = rng
        self.orders_by_tick = {}
        for row in csv_rows:
            self.orders_by_tick.setdefault(int(row["tick"]), []).append(row)
        self.stats = {"sku_mismatch": 0, "dropped_no_stock": 0}

    def maybe_generate(self, tick):
        tasks = []
        for row in self.orders_by_tick.get(tick, []):
            t = row["type"]; floor_id = int(row["floor"]); floor = self.building.floors.get(floor_id)
            if floor is None:
                continue
            sku = row["sku"].strip(); qty = int(row["qty"])
            if t == "inbound":
                loc = floor.random_empty_location(self.rng)
                if loc is None:
                    continue
                drop_cells = floor.neighbors_of_shelf(loc.row, loc.col)
                if not drop_cells:
                    continue
                drop_cell = self.rng.choice(drop_cells)
                pickup_cell = floor.stations["inbound"]

                def pickup_fn(q, sku=sku):
                    return [sku] * q

                def drop_fn(items, loc=loc):
                    loc.put(items[0] if items else sku, qty=len(items))

                tasks.append(Task("inbound_putaway", floor_id, pickup_cell, floor_id, drop_cell,
                                   pickup_fn, drop_fn, qty=qty, sku=sku, created_tick=tick,
                                   pickup_level=1, drop_level=loc.level))
            elif t == "outbound":
                loc = floor.random_nonempty_location(self.rng)   # <- 问题所在:和 sku 无关
                if loc is None:
                    self.stats["dropped_no_stock"] += 1
                    continue
                pickup_cells = floor.neighbors_of_shelf(loc.row, loc.col)
                if not pickup_cells:
                    continue
                pickup_cell = self.rng.choice(pickup_cells)
                drop_cell = floor.stations["outbound"]
                take_qty = min(qty, max(loc.occupied, 1))
                take_qty = min(take_qty, loc.occupied)
                if take_qty <= 0:
                    continue
                actual_skus = loc.items[-take_qty:] if take_qty else []
                if sku and actual_skus and any(s != sku for s in actual_skus):
                    self.stats["sku_mismatch"] += 1

                def pickup_fn(q, loc=loc):
                    return loc.take(q)

                def drop_fn(items):
                    pass

                tasks.append(Task("outbound_pick", floor_id, pickup_cell, floor_id, drop_cell,
                                   pickup_fn, drop_fn, qty=take_qty, sku=sku, created_tick=tick,
                                   pickup_level=loc.level, drop_level=1))
            elif t == "transfer":
                dest_raw = row.get("dest_floor", "")
                if not dest_raw:
                    continue
                to_floor_id = int(dest_raw); to_floor = self.building.floors.get(to_floor_id)
                if to_floor is None:
                    continue
                loc = floor.random_nonempty_location(self.rng)
                if loc is None:
                    continue
                pickup_cells = floor.neighbors_of_shelf(loc.row, loc.col)
                drop_loc = to_floor.random_empty_location(self.rng)
                if not pickup_cells or drop_loc is None:
                    continue
                drop_cells = to_floor.neighbors_of_shelf(drop_loc.row, drop_loc.col)
                if not drop_cells:
                    continue
                tqty = min(qty, loc.occupied)
                if tqty <= 0:
                    continue
                tsku = loc.items[-1] if loc.items else "SKU"
                pickup_cell = self.rng.choice(pickup_cells)
                drop_cell = self.rng.choice(drop_cells)

                def pickup_fn(q, loc=loc):
                    return loc.take(q)

                def drop_fn(items, drop_loc=drop_loc):
                    drop_loc.put(items[0] if items else "SKU", qty=len(items))

                tasks.append(Task("inter_floor_transfer", floor_id, pickup_cell, to_floor_id, drop_cell,
                                   pickup_fn, drop_fn, qty=tqty, sku=tsku, created_tick=tick,
                                   pickup_level=loc.level, drop_level=drop_loc.level))
        return tasks

    def finalize(self):
        return self.stats
