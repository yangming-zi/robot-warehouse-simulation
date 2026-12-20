# -*- coding: utf-8 -*-
"""
把五建筑低压电器工厂园区仿真导出成"同屏平面布局"的单文件 3D 页面
output/campus_3d_flat.html。

和 `export_3d_campus.py`(下拉切换版,仍保留供参考)的核心区别——这版是
针对用户反馈"五栋楼看起来像同一个仓库换了名字,而且应该在一个平面上同时
看到五栋楼,方便以后设计部门间沟通"做的重新设计:

1. **不再是下拉切换场景**,而是一个场景里同时摆放五栋楼(沿 X 轴排开,
   像真实园区的总平面图),共用同一条时间轴,所有机器人同时动。
2. **每栋楼换了不同的装潢主题**,不再是同一个仓库的换皮:
   - 原材料仓库楼: 'rack' 高位货架 + 钢桶(冷色调)
   - 冲压注塑车间楼: 'machine' 重型机台(深色+橙色警示条)
   - 总装车间楼: 'bench' 工作台 + 零件堆(木色+绿色调)
   - 检测包装楼: 'inspect' 检测台 + 监视屏(白色+蓝色光)
   - 成品仓库楼: 'pallet' 码垛整齐的成品箱(暖色、比原材料仓库更规整)
   具体每种主题长什么样,写在 `viz3d/campus_flat_app.js` 的 `addThemedProp()`
   里——不同主题复用同一套网格语义('#'=货架位/机台位/工位等,位置和寻路
   逻辑完全不变),只是视觉外观不同,所以不需要重新验证机器人寻路。

依赖的新引擎文件(同样不修改原仓库场景的 3D 引擎):
    viz3d/campus_flat_template.html
    viz3d/campus_flat_app.js

用法(在 src 目录下):
    python export_3d_campus_flat.py                 # 默认 500 步,5 栋楼
    python export_3d_campus_flat.py --ticks 800      # 自定义步数
    python export_3d_campus_flat.py --gap 30         # 调整楼间距(世界坐标单位)
    python export_3d_campus_flat.py --out 路径.html  # 自定义输出位置
"""
import os
import sys
import json
import argparse

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
ROOT = os.path.join(HERE, "..")
VIZ_DIR = os.path.join(ROOT, "viz3d")

from export_3d_campus import export_campus_3d, BUILD_ORDER

# 每栋楼的装潢主题(见 campus_flat_app.js 的 addThemedProp 了解具体长相)
THEMES = {
    "raw_wh": "rack",
    "stamp_inject": "machine",
    "assembly": "bench",
    "inspect_pack": "inspect",
    "finished_wh": "pallet",
}


def build_html(data, out_path, gap=28):
    def read(name):
        with open(os.path.join(VIZ_DIR, name), encoding="utf-8") as f:
            return f.read()
    template = read("campus_flat_template.html")

    buildings_payload = {k: {"theme": THEMES[k], "data": data[k]} for k in BUILD_ORDER}
    office_payload = {"title": "总部办公楼"}
    payload = {"__order__": BUILD_ORDER, "__buildings__": buildings_payload, "__gap__": gap, "__office__": office_payload}

    btn_html = "".join(f'<button data-k="{k}">{data[k]["title"]}</button>' for k in BUILD_ORDER)
    btn_html = f'<button data-k="__office__">{office_payload["title"]}</button>' + btn_html

    parts = {
        "/*__THREE__*/": read("three.min.js").replace("</script", "<\\/script"),
        "/*__APP__*/": read("campus_flat_app.js"),
        "__DATA__": json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c"),
        "__BLDG_BUTTONS__": btn_html,
    }
    html, i = [], 0
    keys = sorted(parts, key=len, reverse=True)
    while i < len(template):
        for k in keys:
            if template.startswith(k, i):
                html.append(parts[k]); i += len(k); break
        else:
            html.append(template[i]); i += 1
    html = "".join(html)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    return len(html)


def main(argv=None):
    ap = argparse.ArgumentParser(description="导出低压电器工厂园区(五建筑同屏平面布局)3D 页面")
    ap.add_argument("--ticks", type=int, default=500)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--gap", type=float, default=28)
    ap.add_argument("--out", default=os.path.join(ROOT, "output", "campus_3d_flat.html"))
    args = ap.parse_args(argv)

    data = export_campus_3d(n_ticks=args.ticks, seed=args.seed)
    for k in BUILD_ORDER:
        s = data[k]["summary"]
        print(f"[{data[k]['title']}({THEMES[k]})] {len(data[k]['ids'])} 台机器人, {args.ticks} 步, "
              f"完成任务 {s['tasks_completed']}, 抛锚 {s['stranded_events']}, 救援 {s['rescues']}")
    size = build_html(data, args.out, gap=args.gap)
    print(f"已生成 {os.path.abspath(args.out)} ({size / 1024:.0f} KB),双击用 Chrome / Edge 打开。")


if __name__ == "__main__":
    main()
