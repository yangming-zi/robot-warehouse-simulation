# 仓库人形机器人工作场景

多层仓库(默认演示为三层:1F 原材料仓 / 2F 半成品仓 / 3F 成品仓)中,
**所有楼层共享同一个机器人池**的人形机器人执行分拣 / 上下架 / 跨楼层
转运作业。本目录包含完整设计文档 + 可运行仿真代码,集成以下能力:

- N 层楼共享机器人池 + 全局就近调度 + 跨层乘梯
- **货梯口排队位**(每层 4 个,等梯的机器人各占一格,不再挤在同一点)
- **多台货梯 + 优先级调度**(业务任务优先登梯,再平衡/充电位移让路)
- **跨层再平衡策略**(需求趋势 + 积压紧急度 + 趋势预测,动态调配运力)
- **多机器人碰撞/避让**(窄通道排队、迎面冲突不穿模、堵塞时自动绕行/让路/侧身错开)
- **电量管理**(每层 4 个充电位;调度按任务预估耗电挑机器人;电量最低的先拿充电位;
  **电量归零就抛锚**,占着格子等救援拖去充电)
- **货架高度差异**(低/中/高层取货放货耗时不同)
- **真实订单数据接入**(CSV 文件,与随机任务生成器叠加运行)

详细场景设计见 [`docs/仓库人形机器人工作场景设计文档.md`](docs/仓库人形机器人工作场景设计文档.md)。

## 目录结构

```
机器人工作场景/
├── docs/
│   └── 仓库人形机器人工作场景设计文档.md   # 场景/流程/各项能力的设计说明
├── data/
│   └── sample_orders.csv   # 示例真实订单数据(CSV 格式说明见设计文档第8节)
├── src/
│   ├── warehouse.py     # 仓库网格、货架(含高度层级+货架内通道)、库位、充电站、BFS 寻路
│   ├── robot.py         # 人形机器人状态机(行走/抓取/放置/等梯/乘梯/充电)
│   ├── lift.py          # 单台货梯 + 多货梯组(LiftGroup)优先级调度
│   ├── orders.py         # 真实订单 CSV 接入(CsvOrderSource)
│   ├── simulation.py    # Building、任务生成、全局调度器、跨层再平衡
│   │                     # (Rebalancer)、电量管理(BatteryManager)、
│   │                     # 碰撞避让(resolve_collisions)、仿真主循环
│   ├── visualize.py     # 多楼层联动布局图 + 作业过程动画渲染
│   ├── main.py           # 运行入口(内置三层楼 + 两台货梯的演示场景;场景参数在 make_*_sim 里)
│   └── export_3d.py      # 重新生成 3D 页面 output/warehouse_3d.html
├── viz3d/               # 3D 页面用的引擎和脚本(three.min.js、scene_template.html、scene_app.js)
└── output/              # 运行后生成的图片/动画/统计结果、3D 页面和 concept/ 概念图
```

## 环境依赖

需要 Python 3.9+,以及以下第三方库:

```bash
pip install matplotlib pillow
```

(`pillow` 是 `matplotlib` 生成 GIF 动画所需的 `PillowWriter` 依赖。)

## 运行方法

```bash
cd src
python main.py            # 标准场景(默认)
python main.py stranded   # 抛锚演示场景:高耗电,动画里能看到抛锚、堵路、救援
python main.py all        # 两个都跑
```

运行后会在 `output/` 目录生成:

- `floor{N}_layout.png` —— 各楼层静态布局图
- `building_sim.gif` —— 全部楼层联动的人形机器人作业动画(按楼层编号并排
  展示,标题处实时显示所有货梯状态;正在执行跨层再平衡移动的机器人用
  加粗蓝色边框 + 编号后缀 `*` 标出,正在充电/前往充电的用绿色边框 +
  编号后缀 `+` 标出,电量低于 25% 时标签会显示具体电量百分比)
- `stranded_demo.gif` / `summary_stranded_demo.json` —— 抛锚演示场景的动画和统计(运行 `python main.py stranded` 生成)
- `summary.json` —— 仿真统计结果,包括任务完成数、机器人利用率、乘梯
  次数、再平衡调配记录、充电去程记录、各机器人最终电量、真实订单数据
  加载条数等

默认内置场景中,1 层需求较低、2/3 层需求较高,用于演示再平衡策略如何
把运力从 1 层调配到 2/3 层;同时叠加了 `data/sample_orders.csv` 中的
真实订单数据。

## 可调参数

### 建筑结构

| 参数 | 位置 | 说明 |
|------|------|------|
| `floor_ids` | `main.py` | 楼层编号列表,长度即楼层数(支持任意数量) |
| `floor_robot_counts` | `main.py` → `WarehouseBuildingSimulation(...)` | 各楼层初始部署的机器人数量 `{floor_id: n}` |
| `lifts` | `main.py` | 货梯列表,每台货梯可独立设置 `travel_ticks` / `capacity`,服务的楼层范围也可不同 |
| `n_ticks` | `main.py` → `sim.run(...)` | 仿真运行的总步数(时长) |

### 机器人与任务

| 参数 | 位置 | 说明 |
|------|------|------|
| `walk_speed` | `robot.py` → `HumanoidRobot.__init__` | 机器人每步移动的格数 |
| `grasp_ticks` / `place_ticks` | 同上 | 抓取/放置动作的基础耗时(实际耗时还会按货架高度层级调整) |
| `carry_capacity` | 同上 | 单次任务最多携带件数 |
| `inbound_rate` / `outbound_rate` / `inbound_rate_by_floor` / `outbound_rate_by_floor` | `main.py` → `WarehouseBuildingSimulation(...)` | 入库/出库任务到达概率,可按楼层覆盖 |
| `transfer_rate` / `transfer_back_rate` | 同上 | 相邻楼层间正向(编号从小到大)/反向转运任务的到达概率 |

### 电量管理

| 参数 | 位置 | 说明 |
|------|------|------|
| `max_battery` / `drain_per_walk_cell` / `drain_per_action_tick` / `charge_per_tick` | `robot.py` → `HumanoidRobot.__init__` | 电量上限、移动/动作耗电速率、充电速率 |
| `low_battery_threshold` | `main.py` → `WarehouseBuildingSimulation(...)` | 低于此电量的空闲机器人会被派去充电 |
| `battery_check_interval` | 同上 | 多少步检查一次机器人电量 |
| `min_battery_to_work` | 同上 | 调度器指派新任务要求的最低电量,**必须 ≥ `low_battery_threshold`**(原因见设计文档第6节) |

### 跨层再平衡

| 参数 | 位置 | 说明 |
|------|------|------|
| `rebalance_min_robots_per_floor` | `main.py` → `WarehouseBuildingSimulation(...)` | 每层至少保留的机器人数量 |
| `rebalance_check_interval` | 同上 | 多少步统计一次需求/运力结构并检查是否需要调配 |
| `rebalance_cooldown_ticks` | 同上 | 一台机器人被调配后,多少步内不会被再次调配 |
| `rebalance_imbalance_margin` | 同上 | 需求份额与运力份额的最小差距,超过才触发调配 |
| `rebalance_urgency_weight` | 同上 | 积压紧急度信号在需求份额中的权重 |
| `rebalance_trend_weight` | 同上 | 按历史需求份额趋势前瞻外推的强度 |
| `rebalance_history_len` | 同上 | 保留多少个历史窗口用于计算趋势 |
| `rebalance_min_battery` | 同上 | 被选为"捐出"机器人所需的最低电量 |

### 抛锚与救援

| 参数 | 位置 | 说明 |
|------|------|------|
| `rescue_ticks` | `main.py` → `WarehouseBuildingSimulation(...)` | 抛锚后多少步被救援(拖去本层空闲充电位),默认 40 |

`summary.json` 中的 `stranded_events` / `rescues` / `tasks_requeued_after_strand` / `tasks_failed_after_strand` /
`charge_wait_avg_ticks` / `charge_wait_max_ticks` / `idle_park_moves` 记录抛锚、救援、任务去向、充电等位和停靠情况。

### 碰撞避让

| 参数 | 位置 | 说明 |
|------|------|------|
| `patience` | `simulation.py` → `resolve_collisions(...)` | 连续被挡住多少步后触发解堵(绕行/让路),默认 2 |
| `tie_break_rotate_period` | 同上 | 抢格优先级每隔多少步整体反转一次,默认 7(避免固定优先级造成链式死锁) |

`summary.json` 中的 `collision_replans` / `collision_yields` / `collision_passes` 分别记录绕行、让路、侧身错开的次数。

## 真实订单数据格式

`data/sample_orders.csv` 示例文件的列定义见设计文档第 8 节。要接入自己的
订单数据,替换该文件内容(或在 `main.py` 中指向其他 CSV 路径)即可,
格式要求:

```csv
tick,type,floor,sku,qty,dest_floor
12,inbound,1,RM-001,2,
45,outbound,3,FG-002,1,
60,transfer,1,,2,2
```

## 已知环境说明

动画/布局图里的中文标签依赖系统字体:代码会在 `Microsoft YaHei`、`SimHei`、`Noto Sans CJK SC`、
`WenQuanYi Zen Hei`、`SimSun` 中挑选第一个**确实已安装**的使用。Windows 通常自带微软雅黑/黑体。
**如果这几个字体都没有,图片和动画会自动改用英文标签**(不会再出现方块)。
仓库里自带的 `output/` 图片和动画是在没有中文字体的环境里生成的,所以是英文标签;
在你的电脑上运行 `python main.py` 会重新生成中文版并覆盖它们。

## 已知简化 / 后续可扩展方向

见设计文档第 11 节,包括:货梯厅/充电站的排队可视化、更精细的碰撞检测
粒度、货架高度与任务指派的联动、更真实的电量消耗模型、货梯故障/维护
场景、真实 WMS 库位分配算法接入等。

## 3D 实景页面

`output/warehouse_3d.html` 是三层仓库的 3D 交互页面(Chrome / Edge 双击打开,不用联网)。

```
cd src
python export_3d.py          # 按当前仿真参数重新跑两个场景并重新生成 3D 页面
```

- 仿真参数只在 `src/main.py` 的 `make_main_sim` / `make_stranded_sim` 里改一处;改完后 `python main.py all` 更新统计和 GIF,`python export_3d.py` 更新 3D 页面,两个命令互相独立。
- 页面用到的引擎和脚本在 `viz3d/`,一般不用动。
- 操作:左键旋转、右键平移、滚轮缩放、空格播放/暂停、← → 单步、V 切换视角、点机器人跟随、点右侧事件跳转。
