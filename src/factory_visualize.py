# -*- coding: utf-8 -*-
"""
给低压电器工厂仿真画一张二维布局图(不修改 visualize.py,复用它的网格着色方案
`CELL_COLORS` 和中文字体探测逻辑 `HAS_CJK`)。

现状说明:`main.py` / `export_3d.py` 生成的所有图片和 3D 页面,到目前为止都还是
纯仓库场景(货架+机器人上下架/转运),完全没有工站的概念。本脚本是第一个能让人
**看到**"这不再是纯仓库"的产出——在原有的货架网格上,把冲压/注塑/总装/检测/包装
五个工站的位置画出来。仍然只是静态布局图,不是像 `building_sim.gif` 那样的动画,
也没有接入 `export_3d.py` 的 3D 页面(工站需要新的 3D 模型和动画状态,工作量更大,
留作后续)。

用法(在 src 目录下):
    python factory_visualize.py
输出:
    output/factory_floor_layout.png
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
OUTPUT_DIR = os.path.join(HERE, "..", "output")

from warehouse import build_default_floor
from visualize import (CELL_COLORS, STATE_COLORS, HAS_CJK, LOW_BATTERY_THRESHOLD_FOR_DISPLAY,
                       plt, patches, _draw_static_background)
from matplotlib.animation import FuncAnimation, PillowWriter

STAMP_POS, INJECT_POS, ASSEMBLY_POS = (3, 8), (11, 8), (8, 8)
INSPECT_POS, PACK_POS = (0, 5), (0, 11)

STATIONS_ZH = [
    (STAMP_POS, "冲压车间\nSTAMP-1", "#5d4037"),
    (INJECT_POS, "注塑车间\nINJECT-1", "#00838f"),
    (ASSEMBLY_POS, "总装线\nASSEMBLY-1", "#ef6c00"),
    (INSPECT_POS, "检测台\nINSPECT-1", "#6a1b9a"),
    (PACK_POS, "包装线\nPACK-1", "#2e7d32"),
]
STATIONS_EN = [
    (STAMP_POS, "STAMP-1\n(Stamping)", "#5d4037"),
    (INJECT_POS, "INJECT-1\n(Injection)", "#00838f"),
    (ASSEMBLY_POS, "ASSEMBLY-1\n(Assembly)", "#ef6c00"),
    (INSPECT_POS, "INSPECT-1\n(Inspection)", "#6a1b9a"),
    (PACK_POS, "PACK-1\n(Packing)", "#2e7d32"),
]


def draw_factory_layout(floor, save_path):
    stations = STATIONS_ZH if HAS_CJK else STATIONS_EN
    fig, ax = plt.subplots(figsize=(12, 9))
    for r in range(floor.n_rows):
        for c in range(floor.n_cols):
            color = CELL_COLORS.get(floor.grid[r][c], '#ffffff')
            ax.add_patch(patches.Rectangle((c, floor.n_rows - 1 - r), 1, 1,
                                            facecolor=color, edgecolor='white', linewidth=0.5))

    for (row, col), label, color in stations:
        cx, cy = col + 0.5, floor.n_rows - 1 - row + 0.5
        ax.add_patch(patches.Circle((cx, cy), 0.85, facecolor=color, edgecolor='black',
                                    linewidth=1.5, zorder=5, alpha=0.92))
        ax.text(cx, cy, label, ha='center', va='center', color='white', fontsize=8,
               fontweight='bold', zorder=6)

    if HAS_CJK:
        legend_items = [
            patches.Patch(color=CELL_COLORS['#'], label='货架区(零件/原料暂存)'),
            patches.Patch(color=CELL_COLORS['I'], label='入库站'),
            patches.Patch(color=CELL_COLORS['O'], label='出库站'),
            patches.Patch(color=CELL_COLORS['L'], label='货梯接驳口'),
            patches.Patch(color=CELL_COLORS['C'], label='充电位'),
            patches.Patch(color=CELL_COLORS['Q'], label='货梯排队位'),
            patches.Patch(color='#5d4037', label='冲压/注塑/总装/检测/包装工站(新增)'),
        ]
        title = "低压电器(断路器)工厂仿真 —— 五站布局(1层示意)"
    else:
        legend_items = [
            patches.Patch(color=CELL_COLORS['#'], label='Shelf (parts/material buffer)'),
            patches.Patch(color=CELL_COLORS['I'], label='Inbound'),
            patches.Patch(color=CELL_COLORS['O'], label='Outbound'),
            patches.Patch(color=CELL_COLORS['L'], label='Lift door'),
            patches.Patch(color=CELL_COLORS['C'], label='Charging slot'),
            patches.Patch(color=CELL_COLORS['Q'], label='Lift queue slot'),
            patches.Patch(color='#5d4037', label='Workstations (NEW)'),
        ]
        title = "Low-voltage breaker factory sim -- 5-station layout (Floor 1)"

    ax.legend(handles=legend_items, loc='upper center', bbox_to_anchor=(0.5, -0.03), ncol=3, fontsize=9)
    ax.set_xlim(0, floor.n_cols)
    ax.set_ylim(0, floor.n_rows)
    ax.set_aspect('equal')
    ax.set_xticks([]); ax.set_yticks([])
    ax.set_title(title, fontsize=14)
    fig.tight_layout()
    fig.savefig(save_path, dpi=130, bbox_inches='tight')
    plt.close(fig)


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    floor = build_default_floor("floor1", kind="1")
    out_path = os.path.join(OUTPUT_DIR, "factory_floor_layout.png")
    draw_factory_layout(floor, out_path)
    print("已生成:", out_path)


def _draw_stations(ax, floor, station_states):
    """station_states: {station_id: {"pos":(r,c), "label":str, "running":bool}}"""
    for sid, info in station_states.items():
        row, col = info["pos"]
        cx, cy = col + 0.5, floor.n_rows - 1 - row + 0.5
        face = "#2e7d32" if info["running"] else "#5d4037"
        ax.add_patch(patches.Circle((cx, cy), 0.85, facecolor=face, edgecolor='black',
                                    linewidth=2 if info["running"] else 1, zorder=5, alpha=0.92))
        suffix = " \u25b6" if info["running"] else ""   # 运行中加一个三角形标记
        ax.text(cx, cy, info["label"] + suffix, ha='center', va='center', color='white',
               fontsize=7, fontweight='bold', zorder=6)


def animate_factory_simulation(sim, station_history, station_meta, save_path,
                               every_n_tick=2, fps=8, max_frames=150):
    """
    和 `visualize.animate_building_simulation` 的结构一致(复用它的机器人画法),
    额外叠加工站的位置和"运行中/空闲"状态(绿色=正在加工,棕色=空闲/缺料等待)。

    station_history: 和 sim.history 平行、按相同 tick 记录的工站状态列表,
                      每项 {"tick": t, "stations": {station_id: bool(是否在运行)}}
                      (由调用方在驱动循环里每 tick 额外记录一次,因为 Workstation
                      不属于 WarehouseBuildingSimulation,它自己的历史不会自动进
                      sim.history)。
    station_meta: {station_id: {"pos": (row,col), "label": str}}
    """
    building = sim.building
    floor_ids = sorted(building.floors.keys())
    floors = {fid: building.floors[fid] for fid in floor_ids}
    running_by_tick = {h["tick"]: h["stations"] for h in station_history}

    frames = sim.history[::every_n_tick][:max_frames]
    n = len(floor_ids)
    fig, axes = plt.subplots(1, n, figsize=(7 * n, 8))
    if n == 1:
        axes = [axes]

    def draw_frame(frame):
        for ax, fid in zip(axes, floor_ids):
            ax.clear()
            floor = floors[fid]
            _draw_static_background(ax, floor)
            running_map = running_by_tick.get(frame["tick"], {})
            station_states = {sid: {"pos": meta["pos"], "label": meta["label"],
                                    "running": running_map.get(sid, False)}
                              for sid, meta in station_meta.items() if meta["floor_id"] == fid}
            _draw_stations(ax, floor, station_states)
            ax.set_xlim(0, floor.n_cols)
            ax.set_ylim(0, floor.n_rows)
            ax.set_aspect('equal')
            ax.set_xticks([]); ax.set_yticks([])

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
            ax.plot(x, y, marker=marker, markersize=14, color=color,
                    markeredgecolor='black', markeredgewidth=1)
            label = robot_id
            if battery_pct <= LOW_BATTERY_THRESHOLD_FOR_DISPLAY:
                label += f"({battery_pct}%)"
            ax.text(x, y - 0.35, label, ha='center', fontsize=7)

        title = "低压电器工厂仿真" if HAS_CJK else "Factory simulation"
        fig.suptitle(f"{title}  tick={frame['tick']}  pending={frame['pending']}", fontsize=12)
        fig.tight_layout(rect=[0, 0, 1, 0.94])

    def update(frame):
        draw_frame(frame)
        return []

    anim = FuncAnimation(fig, update, frames=frames, blit=False)
    writer = PillowWriter(fps=fps)
    anim.save(save_path, writer=writer)
    plt.close(fig)


if __name__ == "__main__":
    main()
