import argparse
import csv
import math
import statistics
import time
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import NullFormatter

from simulate import MAP_PATH, RUNS_PER_START, SimulationPool, load_map

BOT_PS = (0.005, 0.01, 0.02, 0.04, 0.08)
STRATEGIES = {
    "равновероятная": (0.1, 0.3, 0.3, 0.3),
    "прямолинейная": (0.01, 0.15, 0.70, 0.15),
    "смещённая": (0.1, 0.4, 0.2, 0.4),
}

FIELD_NAMES = {
    "bot_p": "Bot spawn probability",
    "strategy": "Strategy",
    "start": "Start cell",
    "run": "Run number",
    "success": "Success",
    "steps": "Steps",
}
FIELDS = tuple(FIELD_NAMES.values())


def rows_of(rows, bot_p=None, strategy=None):
    return [
        r for r in rows
        if (bot_p is None or r[FIELD_NAMES["bot_p"]] == bot_p)
        and (strategy is None or r[FIELD_NAMES["strategy"]] == strategy)
    ]


def wilson_ci(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    if total == 0:
        return 0.0, 0.0
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)) / denom
    return max(0.0, (center - half) * 100.0), min(100.0, (center + half) * 100.0)


def format_log_x(ax, bot_ps) -> None:
    ax.set_xscale("log")
    ax.set_xticks(bot_ps)
    ax.set_xticklabels([str(p) for p in bot_ps])
    ax.xaxis.set_minor_formatter(NullFormatter())


def run_benchmarks():
    grid, h, w, starts, spawns, target = load_map(MAP_PATH)
    rows = []
    summaries = []
    t0 = time.perf_counter()

    with SimulationPool(grid, h, w, spawns, target) as pool:
        for bot_p in BOT_PS:
            for name, strat in STRATEGIES.items():
                succ_steps = []
                total = len(starts) * RUNS_PER_START
                for start in starts:
                    start_str = f"({start[0]},{start[1]})"
                    for run_idx in range(1, RUNS_PER_START + 1):
                        ok, steps, _ = pool.run_episode(start, bot_p, strat, record=False)
                        if ok:
                            succ_steps.append(steps)
                        rows.append({
                            FIELD_NAMES["bot_p"]: bot_p,
                            FIELD_NAMES["strategy"]: name,
                            FIELD_NAMES["start"]: start_str,
                            FIELD_NAMES["run"]: run_idx,
                            FIELD_NAMES["success"]: int(ok),
                            FIELD_NAMES["steps"]: steps,
                        })
                n_ok = len(succ_steps)
                rate = n_ok / total * 100.0
                avg = statistics.mean(succ_steps) if succ_steps else float("inf")
                summaries.append((rate, avg, bot_p, name, n_ok, total))
                avg_str = f"{avg:.2f}" if succ_steps else "N/A"
                print(
                    f"bot_p={bot_p:<5} | {name:<15} | "
                    f"success={n_ok:>3}/{total} ({rate:5.1f}%) | avg_steps={avg_str}",
                    flush=True,
                )
        peak_bots = pool.peak_bot_processes

    elapsed = time.perf_counter() - t0
    best = max(summaries, key=lambda x: (x[0], -x[1]))
    best_avg = f"{best[1]:.2f}" if math.isfinite(best[1]) else "N/A"
    print(f"\nCompleted {len(rows)} episodes in {elapsed:.2f}s (peak_bot_processes={peak_bots})")
    print(
        f"Best variant: bot_p={best[2]}, strategy={best[3]} "
        f"({best[4]}/{best[5]} = {best[0]:.1f}%, avg_steps={best_avg})"
    )
    return rows


def write_csv(rows, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"results saved to {path}")


def plot_success_rate(rows, out_dir: Path) -> None:
    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    total_per_point = len(rows_of(rows, BOT_PS[0], next(iter(STRATEGIES))))
    for name in STRATEGIES:
        xs, ys, low, high = [], [], [], []
        for bot_p in BOT_PS:
            subset = rows_of(rows, bot_p, name)
            if not subset:
                continue
            n_ok = sum(r[FIELD_NAMES["success"]] for r in subset)
            n_tot = len(subset)
            ci_low, ci_high = wilson_ci(n_ok, n_tot)
            xs.append(bot_p)
            ys.append(n_ok / n_tot * 100.0)
            low.append(ci_low)
            high.append(ci_high)
        ax.plot(xs, ys, marker="o", label=name)
        ax.fill_between(xs, low, high, alpha=0.15)
    format_log_x(ax, BOT_PS)
    ax.set_xlabel("вероятность появления бота")
    ax.set_ylabel("вероятность успеха, %")
    ax.set_title(f"Вероятность успешной доставки ({total_per_point} прогонов на точку, 95% ДИ)")
    ax.set_ylim(0, 100)
    ax.grid(True, alpha=0.3)
    ax.legend(title="стратегия")
    fig.tight_layout()
    path = out_dir / "success_rate.png"
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"graph saved to {path}")


def plot_avg_steps(rows, out_dir: Path) -> None:
    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    for name in STRATEGIES:
        xs, means, q25, q75 = [], [], [], []
        for bot_p in BOT_PS:
            vals = [
                r[FIELD_NAMES["steps"]]
                for r in rows_of(rows, bot_p, name)
                if r[FIELD_NAMES["success"]] == 1
            ]
            if not vals:
                continue
            xs.append(bot_p)
            means.append(statistics.mean(vals))
            if len(vals) >= 2:
                qs = statistics.quantiles(vals, n=4)
                q25.append(qs[0])
                q75.append(qs[2])
            else:
                q25.append(vals[0])
                q75.append(vals[0])
        ax.plot(xs, means, marker="o", label=name)
        ax.fill_between(xs, q25, q75, alpha=0.15)
    format_log_x(ax, BOT_PS)
    ax.set_xlabel("вероятность появления бота")
    ax.set_ylabel("среднее число шагов (успешные прогоны)")
    ax.set_title("Среднее число шагов доставки (заливка: 25%–75% квантили)")
    ax.set_ylim(bottom=0)
    ax.grid(True, alpha=0.3)
    ax.legend(title="стратегия")
    fig.tight_layout()
    path = out_dir / "avg_steps.png"
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"graph saved to {path}")


def plot_steps_boxplot(rows, out_dir: Path) -> None:
    fig, ax = plt.subplots(figsize=(8.5, 4.5))
    names = list(STRATEGIES.keys())
    width = 0.8 / len(names)
    for j, name in enumerate(names):
        data, positions = [], []
        for i, bot_p in enumerate(BOT_PS):
            vals = [
                r[FIELD_NAMES["steps"]]
                for r in rows_of(rows, bot_p, name)
                if r[FIELD_NAMES["success"]] == 1
            ]
            if vals:
                data.append(vals)
                positions.append(i + (j - (len(names) - 1) / 2) * width)
        if data:
            box = ax.boxplot(
                data,
                positions=positions,
                widths=width * 0.9,
                patch_artist=True,
                showmeans=True,
                showfliers=False,
                meanprops={"marker": "x", "markeredgecolor": "red"},
            )
            for patch in box["boxes"]:
                patch.set_facecolor(f"C{j}")
                patch.set_alpha(0.6)
        ax.plot([], [], color=f"C{j}", linewidth=8, alpha=0.6, label=name)
    ax.set_xticks(range(len(BOT_PS)), [str(p) for p in BOT_PS])
    ax.set_xlabel("вероятность появления бота")
    ax.set_ylabel("число шагов доставки (успешные прогоны)")
    ax.set_title("Разброс числа шагов доставки по стратегиям и интенсивности трафика")
    ax.grid(True, axis="y", alpha=0.3)
    ax.set_ylim(bottom=0)
    ax.legend(title="стратегия")
    fig.tight_layout()
    path = out_dir / "steps_boxplot.png"
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"graph saved to {path}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("-o", "--out", default="results", help="directory for csv and graphs")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = Path(__file__).resolve().parent / out_dir

    rows = run_benchmarks()
    write_csv(rows, out_dir / "results.csv")
    plot_success_rate(rows, out_dir)
    plot_avg_steps(rows, out_dir)
    plot_steps_boxplot(rows, out_dir)


if __name__ == "__main__":
    main()
