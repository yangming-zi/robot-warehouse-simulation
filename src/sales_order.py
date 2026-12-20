# -*- coding: utf-8 -*-
"""
订单全流程方案 Phase 1 —— SalesOrder:贯穿"销售下单→图纸→计划排产→生产→
检验→入库→出库质检→发货"全程的真实数据对象(不是走过场的占位符)。

设计见 docs/低压电器工厂制造仿真设计文档.md 的订单全流程方案一节。

## 范围说明(诚实记录)

销售/工程/计划三个办公室阶段用延时抽象(随机 tick 数模拟审批/图纸/排产
耗时),不编造机器人送文件的画面——这几个阶段现实中就是纯单据流转,不涉及
物理搬运。

生产→检验→入库这一段,物料在仿真里不带"这是哪张订单的货"的标签(给每个
物理单品打订单号需要改 Task/Workstation 的底层数据结构,范围大得多)。这里
用"FIFO 占位"近似:订单按下达顺序,占用车间产出序列里连续的一段——第 1~qty
个产出算最先下达的订单,第 qty+1~qty2 个算第二张,以此类推。这段耗时统计
是真实产线节奏驱动出来的,但不是对某个物理零件的逐件追踪,报告里会如实
标注这一点。

出库质检(OUTBOUND-QC-1)和拣货发货是本方案新增的真实物理仿真环节(有真实
机器人任务、真实工站),不是抽象。
"""


class SalesOrder:
    """一张订单的全生命周期状态机。"""

    OFFICE_STAGES = ["sales_review", "drawing", "planning"]
    DURATIONS = {"sales_review": (3, 8), "drawing": (5, 15), "planning": (5, 10)}

    def __init__(self, order_id, sku, qty, created_tick, rng):
        self.order_id = order_id
        self.sku = sku
        self.qty = qty
        self.created_tick = created_tick
        self.rng = rng

        self.stage = "sales_review"
        self.timestamps = {"sales_review": created_tick}
        self.stage_deadline = created_tick + self._draw_duration("sales_review")

        # 车间阶段用 FIFO 占位(见模块说明),由外部编排脚本(order_lifecycle_demo.py)
        # 设置/判定完成,这个类自己不知道车间产出进度。
        self.fifo_start = None    # 进入 production 阶段时,车间累计入库数量的快照
        self.fifo_target = None   # fifo_start + qty,达到这个数就算这张订单的货都到库了

        # 出库质检/发货由 ShipmentOrderSource 驱动,完成后回写这两个时间戳
        self.shipped_qty = 0
        self.scrapped_qty = 0

    def _draw_duration(self, stage):
        lo, hi = self.DURATIONS[stage]
        return self.rng.randint(lo, hi)

    def step(self, tick):
        """推进办公室三阶段(销售/图纸/计划)的状态机,到期自动进入下一阶段。
        production 及之后的阶段不在这里推进,由外部编排脚本按实际完成情况驱动。"""
        if self.stage in self.DURATIONS and tick >= self.stage_deadline:
            idx = self.OFFICE_STAGES.index(self.stage)
            if idx + 1 < len(self.OFFICE_STAGES):
                self.stage = self.OFFICE_STAGES[idx + 1]
                self.timestamps[self.stage] = tick
                self.stage_deadline = tick + self._draw_duration(self.stage)
            else:
                self.stage = "production"
                self.timestamps["production"] = tick

    def mark_stage(self, stage, tick):
        self.stage = stage
        self.timestamps[stage] = tick

    def lifecycle_report(self):
        """生成这张订单的生命周期报告:各阶段耗时、总耗时。"""
        ts = self.timestamps
        stages_order = ["sales_review", "drawing", "planning", "production", "warehouse_ready", "shipped"]
        present = [s for s in stages_order if s in ts]
        durations = {}
        for i in range(len(present) - 1):
            a, b = present[i], present[i + 1]
            durations[f"{a}->{b}"] = ts[b] - ts[a]
        total = (ts[present[-1]] - ts[present[0]]) if len(present) >= 2 else None
        return {
            "order_id": self.order_id, "sku": self.sku, "qty": self.qty,
            "timestamps": dict(ts), "stage_durations": durations, "total_ticks": total,
            "completed": self.stage == "shipped",
            "shipped_qty": self.shipped_qty, "scrapped_qty": self.scrapped_qty,
            "note": "production/warehouse_ready 这段耗时是基于车间产出节奏的 FIFO 占位近似,"
                    "不是对某个物理零件的逐件追踪(见模块顶部说明)。"
                    + ("" if self.stage == "shipped" else " 这张订单截至报告生成时还没走完全程,total_ticks 只是目前已走到的阶段区间,不是完整周期。"),
        }


class OrderBacklog:
    """车间产出的 FIFO 占位簿记:谁先下达到车间,谁先占产出序列的前段。

    注意:占位要按"已经分配出去的占位总量"排队,不能按"已经到货的数量"排队——
    否则后下达但数量小的订单会在到货进度上"插队"到先下达的订单前面
    (比如订单A下达时占[0,20),订单B晚一点下达、数量只要15个,如果按到货数量
    算,到货到17个的时候B会先满足,但A明明先下达,理应先拿到货)。
    """

    def __init__(self):
        self.cumulative_received = 0   # 成品仓库楼累计收到的"合格成品"总数(不是当前库存,是历史总量)
        self.next_claim_start = 0      # 下一张新订单的占位起点(已分配出去的占位总量,不是到货数量)
        self.pending_claims = []       # 还没满足的订单,按下达顺序

    def register(self, order, tick):
        order.fifo_start = self.next_claim_start
        order.fifo_target = self.next_claim_start + order.qty
        self.next_claim_start = order.fifo_target
        self.pending_claims.append(order)

    def on_received(self, qty, tick):
        """成品仓库楼每收到 qty 个新成品时调用一次,检查有没有订单的 FIFO 占位刚好满足。"""
        self.cumulative_received += qty
        satisfied = []
        still_pending = []
        for order in self.pending_claims:
            if self.cumulative_received >= order.fifo_target:
                order.mark_stage("warehouse_ready", tick)
                satisfied.append(order)
            else:
                still_pending.append(order)
        self.pending_claims = still_pending
        return satisfied
