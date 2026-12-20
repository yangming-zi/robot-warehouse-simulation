# -*- coding: utf-8 -*-
"""
真实订单数据接入模块
======================
把外部系统(WMS/ERP)的入库、出库、调拨订单,以 CSV 文件的形式接入仓库仿真,
替代/补充随机任务生成器 TaskGenerator。

CSV 格式(UTF-8,表头行必须包含以下列名,列的顺序任意):
    tick        订单到达的仿真步号(整数)
    type        inbound / outbound / transfer 之一
    floor       订单发生的楼层编号(取货楼层;transfer 时为出发楼层)
    sku         物料/成品编码(任意字符串)
    qty         数量(正整数)
    dest_floor  仅 transfer 类型需要填写,目标楼层编号;其他类型留空

同一个 tick 可以有多行订单。CsvOrderSource 实现与 TaskGenerator 相同的
`maybe_generate(tick)` 接口,因此可以直接替换或与 TaskGenerator 搭配使用——
例如某些楼层用真实订单数据驱动,另一些楼层仍用随机到达率生成兜底任务。

示例文件见 ``data/sample_orders.csv``。
"""
import csv


class CsvOrderSource:
    """
    从 CSV 文件读取订单,按 tick 转换为 Task 对象提供给仿真循环。

    building: Building 对象,用于按楼层随机挑选具体的库位(真实系统中这一步
              通常由 WMS 的库位分配算法完成;这里为了演示接入流程,仍借用
              Floor 的随机库位选择逻辑,只是"订单的时间/类型/数量/楼层"
              来自真实数据而不是随机到达率)。
    task_generator: 复用一个 TaskGenerator 实例的内部构建方法,避免重复
                     实现"如何从一个楼层挑库位、生成 pickup_fn/drop_fn"的
                     逻辑。调用方应传入一个把所有到达率都设为 0 的
                     TaskGenerator,确保它自己不会再额外随机生成任务,
                     只是被 CsvOrderSource 借用其建任务的方法。
    """

    def __init__(self, building, task_generator, csv_path):
        self.building = building
        self.task_generator = task_generator
        self.orders_by_tick = {}
        self._load(csv_path)

    def _load(self, csv_path):
        with open(csv_path, encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                tick = int(row["tick"])
                self.orders_by_tick.setdefault(tick, []).append(row)

    def maybe_generate(self, tick):
        rows = self.orders_by_tick.get(tick)
        if not rows:
            return []
        tasks = []
        for row in rows:
            order_type = row["type"].strip()
            floor_id = int(row["floor"])
            sku = row["sku"].strip()
            qty = int(row["qty"])
            floor = self.building.floors.get(floor_id)
            if floor is None:
                continue
            kind = self.task_generator._floor_kind(floor_id)

            t = None
            if order_type == "inbound":
                t = self.task_generator._make_inbound_task(floor_id, floor, kind, tick, sku=sku, qty=qty)
            elif order_type == "outbound":
                t = self.task_generator._make_outbound_task(floor_id, floor, kind, tick, sku=sku, qty=qty)
            elif order_type == "transfer":
                dest_floor_raw = row.get("dest_floor", "")
                if dest_floor_raw:
                    dest_floor_id = int(dest_floor_raw)
                    t = self.task_generator._make_transfer_task(floor_id, dest_floor_id, tick, qty=qty)
            if t:
                tasks.append(t)
        return tasks

    @property
    def total_orders(self):
        return sum(len(rows) for rows in self.orders_by_tick.values())
