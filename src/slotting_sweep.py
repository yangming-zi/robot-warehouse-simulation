# -*- coding: utf-8 -*-
"""
真实订单数据接入:SKU 正确性修复 + 上架策略对照(不修改 orders.py / simulation.py /
warehouse.py / main.py)。详细问题说明见 slotting.py 顶部注释。

用法(在 src 目录下):
    python slotting_sweep.py fix        # legacy(现状) vs sku_random(修复后),CSV 订单单独驱动
    python slotting_sweep.py putaway    # random 上架 vs ABC 就近上架,叠加背景随机流量后对比
    python slotting_sweep.py all        # 两组都跑
"""
import os
import sys
import json
import csv
from collections import Counter

os.environ.setdefault("MPLBACKEND", "Agg")
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
OUTPUT_DIR = os.path.join(HERE, "..", "output")
DATA_DIR = os.path.join(HERE, "..", "data")

from warehouse import build_default_floor                       # noqa: E402
from lift import Lift, LiftGroup                                 # noqa: E402
from simulation import Building, WarehouseBuildingSimulation     # noqa: E402
from slotting import (SkuAwareOrderSource, LegacyOrderSource,     # noqa: E402
                      random_putaway, make_abc_putaway)

TICKS = 600
ORDERS_CSV = os.path.join(DATA_DIR, "sample_orders_large.csv")


def load_rows():
    with open(ORDERS_CSV, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def sku_freq_rank(rows):
    cnt = Counter(r["sku"] for r in rows if r["type"] == "outbound" and r["sku"])
    items = sorted(cnt.items(), key=lambda kv: kv[1])
    n = len(items)
    return {sku: (i + 1) / n for i, (sku, _c) in enumerate(items)} if n else {}


def build_building():
    floor_ids = (1, 2, 3)
    floors = {fid: build_default_floor(f"floor{fid}", kind=str(fid)) for fid in floor_ids}
    lifts = [Lift(lift_id=name, floor_ids=list(floor_ids), travel_ticks=5, capacity=2)
             for name in ("货梯A", "货梯B")]
    return Building(floors=floors, lift_group=LiftGroup(lifts))


def make_sim(mode, seed, rows, freq_rank, with_background=False, abc_min_frac=0.7):
    """mode: 'legacy' | 'sku_random' | 'sku_abc'"""
    building = build_building()
    rates = dict(inbound_rate_by_floor={1: 0.0, 2: 0.0, 3: 0.0},
                 outbound_rate_by_floor={1: 0.0, 2: 0.0, 3: 0.0},
                 transfer_rate=0.0, transfer_back_rate=0.0)
    if with_background:
        rates = dict(inbound_rate_by_floor={1: 0.02, 2: 0.015, 3: 0.01},
                     outbound_rate_by_floor={1: 0.005, 2: 0.02, 3: 0.05},
                     transfer_rate=0.02, transfer_back_rate=0.005)
    sim = WarehouseBuildingSimulation(
        building, floor_robot_counts={1: 2, 2: 3, 3: 3}, seed=seed,
        rebalance_min_robots_per_floor=1, rebalance_check_interval=20,
        rebalance_cooldown_ticks=40, rebalance_imbalance_margin=0.15,
        rebalance_urgency_weight=0.5, rebalance_trend_weight=1.0, rebalance_history_len=5,
        rebalance_min_battery=35.0, low_battery_threshold=25.0, battery_check_interval=5,
        min_battery_to_work=25.0, **rates,
    )
    if mode == "legacy":
        src = LegacyOrderSource(building, sim.rng, rows)
    elif mode == "sku_random":
        src = SkuAwareOrderSource(building, sim.rng, rows, putaway_fn=random_putaway, max_wait_ticks=200)
    elif mode == "sku_abc":
        pf = make_abc_putaway(freq_rank)  # 默认 1-rank 窗口,较激进
        if abc_min_frac is not None:
            def pf(floor, sku, rng, _rank=freq_rank, _mf=abc_min_frac):
                cands = [loc for loc in floor.locations.values() if not loc.is_full]
                if not cands:
                    return None
                rank = _rank.get(sku)
                if rank is None:
                    return rng.choice(cands)
                from slotting import _loc_dist_to_outbound
                scored = [(d, loc) for d, loc in
                          ((_loc_dist_to_outbound(floor, c), c) for c in cands) if d is not None]
                if not scored:
                    return rng.choice(cands)
                scored.sort(key=lambda x: x[0])
                n = len(scored)
                window = max(1, int(n * max(_mf, 1.0 - rank)))
                pool = scored[:window] if rank >= 0.5 else scored[-window:]
                return rng.choice(pool)[1]
        src = SkuAwareOrderSource(building, sim.rng, rows, putaway_fn=pf, max_wait_ticks=200)
    else:
        raise ValueError(mode)
    sim.extra_task_source = src
    return sim, src


def run_fix_comparison(rows, freq_rank, seeds):
    out = {"legacy": [], "sku_random": []}
    for sd in seeds:
        for mode in ("legacy", "sku_random"):
            sim, src = make_sim(mode, sd, rows, freq_rank)
            sim.run(n_ticks=TICKS)
            s = sim.summary()
            row = {"tasks_completed": s["tasks_completed"], "pending_at_end": s["pending_at_end"],
                  "collision_replans": s["collision_replans"]}
            row.update(src.finalize())
            out[mode].append(row)
    return out


def run_putaway_comparison(rows, freq_rank, seeds, with_background=True, abc_min_frac=0.7):
    out = {"random": [], "abc": []}
    for sd in seeds:
        for mode, m in (("random", "sku_random"), ("abc", "sku_abc")):
            sim, src = make_sim(m, sd, rows, freq_rank, with_background=with_background, abc_min_frac=abc_min_frac)
            sim.run(n_ticks=TICKS)
            s = sim.summary()
            out[mode].append({"tasks_completed": s["tasks_completed"], "pending_at_end": s["pending_at_end"],
                              "collision_replans": s["collision_replans"]})
    return out


def _mean(rows, key):
    vals = [r[key] for r in rows]
    return round(sum(vals) / len(vals), 2) if vals else 0.0


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    rows = load_rows()
    freq_rank = sku_freq_rank(rows)
    total_outbound = sum(1 for r in rows if r["type"] == "outbound")
    seeds = list(range(1, 31))
    result = {"n_orders": len(rows), "total_outbound": total_outbound, "seeds": seeds}

    if which in ("fix", "all"):
        print("== legacy(现状) vs sku_random(修复后) ==")
        fix = run_fix_comparison(rows, freq_rank, seeds)
        result["fix"] = fix
        mismatch_rate = _mean(fix["legacy"], "sku_mismatch") / total_outbound
        print(f"legacy: 完成任务均值={_mean(fix['legacy'],'tasks_completed')}  "
              f"物理取错货均值={_mean(fix['legacy'],'sku_mismatch')}(占出库订单 {mismatch_rate:.1%})")
        print(f"sku_random: 完成任务均值={_mean(fix['sku_random'],'tasks_completed')}  "
              f"曾缺货排队={_mean(fix['sku_random'],'backlogged')}  "
              f"等到货的={_mean(fix['sku_random'],'fulfilled_after_wait')}  "
              f"仿真结束仍未满足={_mean(fix['sku_random'],'never_fulfilled')}")

    if which in ("putaway", "all"):
        print("\n== random 上架 vs ABC 就近上架(叠加背景随机流量) ==")
        pw = run_putaway_comparison(rows, freq_rank, seeds[:15])
        result["putaway"] = pw
        for mode in ("random", "abc"):
            print(f"{mode}: 完成任务均值={_mean(pw[mode],'tasks_completed')}  "
                  f"积压均值={_mean(pw[mode],'pending_at_end')}  "
                  f"碰撞绕行均值={_mean(pw[mode],'collision_replans')}")

    with open(os.path.join(OUTPUT_DIR, "slotting_sweep_results.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
