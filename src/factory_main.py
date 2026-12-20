# -*- coding: utf-8 -*-
"""
低压电器工厂仿真的统一运行入口(不修改 main.py / simulation.py / robot.py /
warehouse.py / factory.py / factory_demo_full.py / factory_animate.py /
factory_visualize.py)。

背景:工厂场景的验证过程中先后产出了 `factory_demo.py`(三站)、
`factory_demo_full.py`(五站+统计 JSON)、`factory_animate.py`(动画 GIF)、
`factory_visualize.py`(静态布局图)几个独立脚本,各跑各的,没有一个统一入口。
本脚本参照 `main.py` 的 `python main.py [main|stranded|all]` 风格,把它们
串起来,作为工厂场景今后的标准使用方式。

用法(在 src 目录下):
    python factory_main.py run            # 跑五站链路,写 output/summary_factory.json
    python factory_main.py run 5          # 跑 5 个种子
    python factory_main.py layout         # 生成 output/factory_floor_layout.png
    python factory_main.py animate        # 生成 output/factory_sim.gif
    python factory_main.py all            # 以上三样都做(run 用 1 个种子)

当前场景参数(机器人数、工站节拍、布局变体等)集中定义在 `factory_demo_full.py`
和 `factory_animate.py` 里,本脚本只是编排,不重复定义参数。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import factory_demo_full
import factory_animate
import factory_visualize
from layout_variants import build_floor


def cmd_run(n_seeds=1):
    sys.argv = ["factory_demo_full.py", str(n_seeds)]
    factory_demo_full.main()


def cmd_layout():
    os.makedirs(factory_visualize.OUTPUT_DIR, exist_ok=True)
    floor = build_floor("floor1", variant="combo")
    out_path = os.path.join(factory_visualize.OUTPUT_DIR, "factory_floor_layout.png")
    factory_visualize.draw_factory_layout(floor, out_path)
    print("已生成:", out_path)


def cmd_animate():
    factory_animate.main()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    which = argv[0] if argv else "run"
    n_seeds = int(argv[1]) if len(argv) > 1 else 1

    if which in ("run", "all"):
        cmd_run(n_seeds)
    if which in ("layout", "all"):
        cmd_layout()
    if which in ("animate", "all"):
        cmd_animate()
    if which not in ("run", "layout", "animate", "all"):
        print("用法: python factory_main.py [run|layout|animate|all] [种子数,仅 run 用]")


if __name__ == "__main__":
    main()
