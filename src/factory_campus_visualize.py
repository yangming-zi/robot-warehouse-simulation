# -*- coding: utf-8 -*-
"""
低压电器工厂园区(多建筑版)的真实可视化——不是示意图,而是每栋建筑各自真实的
网格布局(货架/工站/机器人位置),三栋楼并排展示,直接对应 `factory_campus.py`
跑出来的仿真(不修改 visualize.py / factory_visualize.py,只是复用它们已经
验证过的配色方案 `CELL_COLORS`/`STATE_COLORS`、中文字体探测 `HAS_CJK`、
静态背景画法 `_draw_static_background`)。

和之前的 `campus_layout.png`(纯示意图,矩形+箭头)不同,这里画的是每栋楼
**实际的货架网格、工站位置、机器人实时位置**,动画还原仿真过程本身。

用法(在 src 目录下跑完 factory_campus.py 的仿真后,把 sim/station_history/
station_meta 传进来):见 `factory_campus_animate.py`。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from visualize import CELL_COLORS, STATE_COLORS, HAS_CJK, LOW_BATTERY_THRESHOLD_FOR_DISPLAY, \
    plt, patches, _draw_static_background
from matplotlib.animation import FuncAnimation, PillowWriter


def _draw_stations(ax, floor, station_states):
    """和 factory_visualize._draw_stations 相同的画法(工站用圆圈,运行中标三角)。"""
    for sid, info in station_states.items():
        row, col = info["pos"]
        cx, cy = col + 0.5, floor.n_rows - 1 - row + 0.5
        face = "#2e7d32" if info["running"] else "#5d4037"
        ax.add_patch(patches.Circle((cx, cy), 0.85, facecolor=face, edgecolor='black',
                                    linewidth=2 if info["running"] else 1, zorder=5, alpha=0.92))
        suffix = " \u25b6" if info["running"] else ""
        ax.text(cx, cy, info["label"] + suffix, ha='center', va='center', color='white',
               fontsize=7, fontweight='bold', zorder=6)


def draw_campus_static_layout(building_configs, save_path):
    """
    画每栋楼真实网格布局的静态总览(并排小图,不是动画)。
    building_configs: [{"title": str, "floor": Floor对象, "stations": {sid:{"pos","label"}}}]
    """
    n = len(building_configs)
    fig, axes = plt.subplots(1, n, figsize=(7 * n, 8))
    if n == 1:
        axes = [axes]
    for ax, cfg in zip(axes, building_configs):
        floor = cfg["floor"]
        _draw_static_background(ax, floor)
        station_states = {sid: {"pos": meta["pos"], "label": meta["label"], "running": False}
                          for sid, meta in cfg["stations"].items()}
        _draw_stations(ax, floor, station_states)
        ax.set_xlim(0, floor.n_cols)
        ax.set_ylim(0, floor.n_rows)
        ax.set_aspect('equal')
        ax.set_xticks([]); ax.set_yticks([])
        ax.set_title(cfg["title"], fontsize=13, fontweight="bold")
    title = "低压电器工厂园区 — 各建筑真实布局(非示意图)" if HAS_CJK else \
            "Factory campus -- real per-building layouts (not schematic)"
    fig.suptitle(title, fontsize=15)
    fig.tight_layout(rect=[0, 0, 1, 0.94])
    fig.savefig(save_path, dpi=130, bbox_inches='tight')
    plt.close(fig)


def animate_campus_simulation(building_configs, save_path, every_n_tick=2, fps=8, max_frames=150):
    """
    building_configs: [{"title": str, "sim": WarehouseBuildingSimulation(单层),
                        "station_history": [...], "station_meta": {sid:{"pos","label"}}}]
    每个 building 一个子图,各自画自己楼的网格、工站、机器人,标题标明楼名——
    直接让人看出"这是三栋不同的楼",而不是一栋楼的几层。

    假设各 sim 是在同一个主循环里逐 tick 同步推进的(factory_campus.py 就是这样做的),
    所以用第一个 sim 的 history 长度确定取多少帧,其余 sim 按相同下标对齐。
    """
    n = len(building_configs)
    fig, axes = plt.subplots(1, n, figsize=(7 * n, 8))
    if n == 1:
        axes = [axes]

    ref_history = building_configs[0]["sim"].history
    frame_indices = list(range(0, len(ref_history), every_n_tick))[:max_frames]

    running_by_tick = []
    for cfg in building_configs:
        running_by_tick.append({h["tick"]: h["stations"] for h in cfg["station_history"]})

    def draw_frame(idx):
        for ax, cfg, running_map_all in zip(axes, building_configs, running_by_tick):
            ax.clear()
            sim = cfg["sim"]
            floor = sim.building.floors[1]   # 每栋楼这版都是单层
            frame = sim.history[idx] if idx < len(sim.history) else sim.history[-1]
            _draw_static_background(ax, floor)
            running_map = running_map_all.get(frame["tick"], {})
            station_states = {sid: {"pos": meta["pos"], "label": meta["label"],
                                    "running": running_map.get(sid, False)}
                              for sid, meta in cfg["station_meta"].items()}
            _draw_stations(ax, floor, station_states)
            for entry in frame["robots"]:
                robot_id, floor_id, pos, state, carrying, is_relocating, is_charging_trip, battery_pct = entry
                row, col = pos
                x, y = col + 0.5, floor.n_rows - 1 - row + 0.5
                color = STATE_COLORS.get(state, "#000000")
                marker = 'o' if not carrying else 's'
                ax.plot(x, y, marker=marker, markersize=13, color=color,
                        markeredgecolor='black', markeredgewidth=1)
                label = robot_id
                if battery_pct <= LOW_BATTERY_THRESHOLD_FOR_DISPLAY:
                    label += f"({battery_pct}%)"
                ax.text(x, y - 0.35, label, ha='center', fontsize=6)
            ax.set_xlim(0, floor.n_cols)
            ax.set_ylim(0, floor.n_rows)
            ax.set_aspect('equal')
            ax.set_xticks([]); ax.set_yticks([])
            ax.set_title(f"{cfg['title']}  tick={frame['tick']}  待处理={frame['pending']}", fontsize=11)
        title = f"低压电器工厂园区仿真({n}栋独立建筑)" if HAS_CJK else f"Factory campus simulation ({n} buildings)"
        fig.suptitle(title, fontsize=14)
        fig.tight_layout(rect=[0, 0, 1, 0.94])

    def update(idx):
        draw_frame(idx)
        return []

    anim = FuncAnimation(fig, update, frames=frame_indices, blit=False)
    writer = PillowWriter(fps=fps)
    anim.save(save_path, writer=writer)
    plt.close(fig)
