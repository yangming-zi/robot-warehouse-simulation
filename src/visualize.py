# -*- coding: utf-8 -*-
"""
可视化模块(多楼层 + 多货梯 + 电量/充电联动版)
====================================================
把 WarehouseBuildingSimulation 的历史快照渲染成一张"各楼层并排"的动画 GIF,
标题处展示所有货梯的当前状态(停靠楼层/运行方向/剩余时间/载客)。
机器人标记会体现:是否携带货物、是否在执行再平衡/充电位移、电量是否偏低。
"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patches as patches
from matplotlib.animation import FuncAnimation, PillowWriter

plt.rcParams['axes.unicode_minus'] = False
# 按顺序挑选第一个"确实已安装"的中文字体。注意:给 rcParams 赋值不会因字体不存在而报错,
# 所以必须先对照 matplotlib 已知的字体列表,否则永远只会选中第一个候选并显示成方块。
from matplotlib import font_manager as _fm
_CJK_CANDIDATES = ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "WenQuanYi Zen Hei", "SimSun"]
_installed = {f.name for f in _fm.fontManager.ttflist}
_chosen = next((c for c in _CJK_CANDIDATES if c in _installed), None)
if _chosen:
    plt.rcParams['font.sans-serif'] = [_chosen] + list(plt.rcParams['font.sans-serif'])

# 没有任何中文字体时(例如无头服务器/沙箱),图里的中文会变成方块。此时自动改用英文标签,
# 保证生成的图片/动画仍然可读;有中文字体的机器上行为不变。
HAS_CJK = _chosen is not None
_LEGEND_EN = {'货架区': 'Shelves', '入库站': 'Inbound', '出库站': 'Outbound', '货梯接驳口': 'Lift door',
              '充电位': 'Charging slot', '货梯排队位': 'Lift queue slot', '实墙': 'Wall', '通道(可通行)': 'Aisle'}
_FLOOR_TITLES_EN = {1: '1F Raw materials', 2: '2F Semi-finished', 3: '3F Finished goods'}


def _ascii_title(title):
    t = "".join(ch for ch in title if ord(ch) < 128).strip()
    return (t + " layout").strip() if t else "Floor layout"


def _lift_text_en(lifts):
    parts = []
    for i, l in enumerate(lifts):
        name = f"Lift{chr(65 + i)}"
        if l["target_floor"] is not None:
            parts.append(f"{name} {l['current_floor']}->{l['target_floor']} ({len(l['riders'])} aboard)")
        else:
            parts.append(f"{name} @{l['current_floor']}F")
    return " | ".join(parts)


CELL_COLORS = {
    '.': '#f5f5f5',
    '#': '#8d6e63',
    'I': '#42a5f5',
    'O': '#ef5350',
    'L': '#ab47bc',
    'C': '#2e7d32',
    'Q': '#ce93d8',
    'X': '#424242',
}

STATE_COLORS = {
    "空闲": "#9e9e9e",
    "行走中": "#ffa726",
    "抓取中": "#ffee58",
    "放置中": "#26c6da",
    "等待货梯": "#8e24aa",
    "乘梯中": "#5e35b1",
    "充电中": "#2e7d32",
    "抛锚": "#b71c1c",
}

FLOOR_TITLES = {
    1: "一层 · 原材料仓",
    2: "二层 · 半成品仓",
    3: "三层 · 成品仓",
}

LOW_BATTERY_THRESHOLD_FOR_DISPLAY = 25


def _floor_title(fid, n_floors):
    if not HAS_CJK:
        return _FLOOR_TITLES_EN.get(fid, f"{fid}F")
    if fid in FLOOR_TITLES:
        return FLOOR_TITLES[fid]
    return f"第{fid}层"


def draw_floor_layout(floor, title, save_path):
    """绘制某一楼层的静态布局图(货架/通道/入库出库/货梯/充电站位置)。"""
    fig, ax = plt.subplots(figsize=(10, 7.5))
    for r in range(floor.n_rows):
        for c in range(floor.n_cols):
            color = CELL_COLORS.get(floor.grid[r][c], '#ffffff')
            ax.add_patch(patches.Rectangle((c, floor.n_rows - 1 - r), 1, 1,
                                            facecolor=color, edgecolor='white', linewidth=0.5))

    legend_items = [
        patches.Patch(color=CELL_COLORS['#'], label='货架区'),
        patches.Patch(color=CELL_COLORS['I'], label='入库站'),
        patches.Patch(color=CELL_COLORS['O'], label='出库站'),
        patches.Patch(color=CELL_COLORS['L'], label='货梯接驳口'),
        patches.Patch(color=CELL_COLORS['C'], label='充电位'),
        patches.Patch(color=CELL_COLORS['Q'], label='货梯排队位'),
        patches.Patch(color=CELL_COLORS['X'], label='实墙'),
        patches.Patch(color=CELL_COLORS['.'], label='通道(可通行)'),
    ]
    if not HAS_CJK:
        for _p in legend_items:
            _p.set_label(_LEGEND_EN.get(_p.get_label(), _p.get_label()))
    ax.legend(handles=legend_items, loc='upper center', bbox_to_anchor=(0.5, -0.03), ncol=5)
    ax.set_xlim(0, floor.n_cols)
    ax.set_ylim(0, floor.n_rows)
    ax.set_aspect('equal')
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_title(title if HAS_CJK else _ascii_title(title), fontsize=14)
    fig.tight_layout()
    fig.savefig(save_path, dpi=130, bbox_inches='tight')
    plt.close(fig)


def _draw_static_background(ax, floor):
    for r in range(floor.n_rows):
        for c in range(floor.n_cols):
            color = CELL_COLORS.get(floor.grid[r][c], '#ffffff')
            ax.add_patch(patches.Rectangle((c, floor.n_rows - 1 - r), 1, 1,
                                            facecolor=color, edgecolor='white', linewidth=0.5))


def animate_building_simulation(sim, save_path, every_n_tick=2, fps=8, max_frames=150, start_tick=0):
    """
    把多楼层联动仿真的历史快照渲染成一张左右并排(按楼层编号从小到大)的
    GIF 动画,所有货梯的状态显示在整张图的主标题处。
    """
    building = sim.building
    floor_ids = sorted(building.floors.keys())
    floors = {fid: building.floors[fid] for fid in floor_ids}
    # start_tick: 只渲染该 tick 之后的帧(用来把镜头对准事件集中的时段)
    frames = [f for f in sim.history if f["tick"] > start_tick][::every_n_tick][:max_frames]

    n = len(floor_ids)
    fig, axes = plt.subplots(1, n, figsize=(6 * n, 7.5))
    if n == 1:
        axes = [axes]

    def draw_frame(frame):
        for ax, fid in zip(axes, floor_ids):
            ax.clear()
            floor = floors[fid]
            _draw_static_background(ax, floor)
            ax.set_xlim(0, floor.n_cols)
            ax.set_ylim(0, floor.n_rows)
            ax.set_aspect('equal')
            ax.set_xticks([])
            ax.set_yticks([])
            ax.set_title(_floor_title(fid, n), fontsize=13)

        ax_by_floor = dict(zip(floor_ids, axes))
        for entry in frame["robots"]:
            robot_id, floor_id, pos, state, carrying, is_relocating, is_charging_trip, battery_pct = entry
            if floor_id not in ax_by_floor:
                continue
            ax = ax_by_floor[floor_id]
            floor = floors[floor_id]
            row, col = pos
            x, y = col + 0.5, floor.n_rows - 1 - row + 0.5
            color = STATE_COLORS.get(state, "#000000")
            marker = 'o' if not carrying else 's'
            if state == "乘梯中":
                marker = '^'
            if state == "抛锚":
                marker = 'X'

            if is_relocating:
                edge_color, edge_width = '#1565c0', 2.5
            elif is_charging_trip or state == "充电中":
                edge_color, edge_width = '#2e7d32', 2.5
            else:
                edge_color, edge_width = 'black', 1

            ax.plot(x, y, marker=marker, markersize=16, color=color,
                    markeredgecolor=edge_color, markeredgewidth=edge_width)

            suffix = ""
            if is_relocating:
                suffix = "*"
            elif is_charging_trip or state == "充电中":
                suffix = "+"
            if state == "抛锚":
                suffix = "!"
            label = f"{robot_id}{suffix}"
            if battery_pct <= LOW_BATTERY_THRESHOLD_FOR_DISPLAY:
                label += f"({battery_pct}%)"
            ax.text(x, y - 0.35, label, ha='center', fontsize=8)

        lift_status = " | ".join(l["status_text"] for l in frame["lifts"])
        n_stranded = sum(1 for e in frame["robots"] if e[3] == "抛锚")
        stranded_txt = f"  抛锚={n_stranded}" if n_stranded else ""
        if HAS_CJK:
            head = f"tick={frame['tick']}  待分配任务={frame['pending']}{stranded_txt}  |  {lift_status}"
        else:
            head = (f"tick={frame['tick']}  pending={frame['pending']}"
                    + (f"  stranded={n_stranded}" if n_stranded else "")
                    + "  |  " + _lift_text_en(frame["lifts"]))
        fig.suptitle(head, fontsize=12)
        fig.tight_layout(rect=[0, 0, 1, 0.93])

    def update(frame):
        draw_frame(frame)
        return []

    anim = FuncAnimation(fig, update, frames=frames, blit=False)
    writer = PillowWriter(fps=fps)
    anim.save(save_path, writer=writer)
    plt.close(fig)
