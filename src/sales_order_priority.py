# -*- coding: utf-8 -*-
"""
订单全流程方案 Phase 3(一部分)—— 多订单并发优先级插队。

不改动 Phase 1 的 sales_order.py 任何一行:`OrderBacklog` 的 FIFO 占位逻辑
已经验证过(两张订单插队 bug 的修复),这里只用子类覆盖 register() 一个方法,
on_received() 完全复用父类不动——它只逐个检查 order.fifo_target 是否被
cumulative_received 追上,和 pending_claims 列表的顺序无关,所以插队重排
不需要跟着改它。

优先级规则(刻意保守,不假装"插队是免费的,也不假装能精确建模真实工厂插单"):
- SalesOrder 本身没有 priority 字段(没有改 sales_order.py),这里按
  "鸭子类型"读取 getattr(order, "priority", 2):数字越小优先级越高,
  2=普通(默认,没设置就当普通,不影响旧数据/旧脚本),1=加急,3=次要。
- 加急订单只能插到"车间产出序列还没排到它"的订单前面(判定条件:
  existing.fifo_start is None 或 existing.fifo_start >= 当前累计入库量,
  说明这张订单一个都还没收到)。
- 已经在"进行中"的订单(fifo_start < 累计入库量,说明已经有部分货在流向它)
  永远不会被插队顶替——物理上已经产出、正在流向它的货不能收回去重分配,
  这是这个近似模型里唯一的硬限制,也是和真实工厂最接近的地方。
- 插队发生后,从插入点开始到队尾的订单 fifo_start/fifo_target 整体顺延,
  已经分配给"进行中"订单的窗口完全不变。

发货环节(谁先拿到发货口放出来的合格品)用的是单独一份"发货等待队列"
(不是 OrderBacklog.pending_claims,那是入库占位,发货是另一件事),这里
提供 priority_insert_ship_queue() 做同样风格的插队,规则更简单:
已经发过货的订单(shipped_qty > 0)不能被顶替,其余按优先级插队。
"""

from sales_order import OrderBacklog

PRIORITY_LABELS = {1: "加急", 2: "普通", 3: "次要"}
DEFAULT_PRIORITY = 2


class PriorityOrderBacklog(OrderBacklog):
    """支持"加急"订单插队的车间产出 FIFO 占位簿记。见模块顶部说明。"""

    def register(self, order, tick):
        order.priority = getattr(order, "priority", DEFAULT_PRIORITY)
        pending = self.pending_claims
        insert_at = len(pending)
        for i, existing in enumerate(pending):
            started = existing.fifo_start is not None and existing.fifo_start < self.cumulative_received
            if started:
                continue  # 已经在产出序列里"进行中",不能被顶替
            existing_priority = getattr(existing, "priority", DEFAULT_PRIORITY)
            if existing_priority > order.priority:
                insert_at = i
                break
        pending.insert(insert_at, order)
        self._recompute_windows_from(insert_at)

    def _recompute_windows_from(self, start_idx):
        pending = self.pending_claims
        if start_idx == 0:
            cursor = self.cumulative_received
        else:
            prev_target = pending[start_idx - 1].fifo_target
            cursor = prev_target if (prev_target is not None and prev_target >= self.cumulative_received) \
                else self.cumulative_received
        for order in pending[start_idx:]:
            order.fifo_start = cursor
            order.fifo_target = cursor + order.qty
            cursor = order.fifo_target
        self.next_claim_start = cursor


def priority_insert_ship_queue(queue, order):
    """把 order 按优先级插入发货等待队列 queue(原地修改,不返回新列表)。"""
    order.priority = getattr(order, "priority", DEFAULT_PRIORITY)
    insert_at = len(queue)
    for i, existing in enumerate(queue):
        if existing.shipped_qty > 0:
            continue  # 已经开始发货,不能被顶替
        existing_priority = getattr(existing, "priority", DEFAULT_PRIORITY)
        if existing_priority > order.priority:
            insert_at = i
            break
    queue.insert(insert_at, order)
