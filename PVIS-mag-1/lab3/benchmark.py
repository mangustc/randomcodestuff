import argparse
import csv
import re
import statistics
import subprocess
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

PROCESS_COUNTS = (2, 3, 6)
OUT_DIR = Path(__file__).with_name("results")
MAIN_SCRIPT = Path(__file__).with_name("main.py")
FIELDS = ("Processes", "Run", "Time, s")
TIME_RE = re.compile(r"^time:\s*([0-9.]+)\s*s$", re.MULTILINE)


def run_once(procs: int) -> float:
    res = subprocess.run(
        ["mpiexec", "-n", str(procs), sys.executable, str(MAIN_SCRIPT), "--exit-on-network-error"],
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    match = TIME_RE.search(res.stdout)
    if match is None:
        raise RuntimeError(f"Could not parse time from output:\n{res.stdout}")
    return float(match.group(1))


def benchmark(runs: int) -> list[dict]:
    rows = []
    for procs in PROCESS_COUNTS:
        times = []
        failures = 0
        while len(times) < runs:
            try:
                t = run_once(procs)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
                failures += 1
                print(f"procs={procs} failed ({type(e).__name__}), discarding run", flush=True)
                if failures >= 10:
                    raise RuntimeError(f"Too many consecutive failures for procs={procs}") from e
                continue
            failures = 0
            times.append(t)
            run = len(times)
            rows.append({
                "Processes": procs,
                "Run": run,
                "Time, s": round(t, 4),
            })
            print(
                f"procs={procs} run={run}, time={t:.3f} s, median={statistics.median(times):.3f} s",
                flush=True,
            )
    return rows


def write_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"results saved to {path}")


def values_for(rows: list[dict], procs: int) -> list[float]:
    return [r["Time, s"] for r in rows if r["Processes"] == procs]


def plot_times(rows: list[dict], path: Path, runs: int) -> None:
    means, lows, highs = [], [], []
    for procs in PROCESS_COUNTS:
        vals = values_for(rows, procs)
        means.append(statistics.mean(vals))
        lows.append(min(vals))
        highs.append(max(vals))

    fig, ax = plt.subplots(figsize=(7, 4.5))
    ax.plot(PROCESS_COUNTS, means, marker="o")
    ax.fill_between(PROCESS_COUNTS, lows, highs, alpha=0.15)
    ax.set_xlabel("количество процессов")
    ax.set_ylabel("время обработки, с")
    ax.set_title(f"Время обработки, {runs} повторений")
    ax.set_xticks(PROCESS_COUNTS)
    ax.set_ylim(bottom=0)
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"graph saved to {path}")


def plot_boxplot(rows: list[dict], path: Path, runs: int) -> None:
    data = [values_for(rows, procs) for procs in PROCESS_COUNTS]
    fig, ax = plt.subplots(figsize=(7, 4.5))
    box = ax.boxplot(
        data,
        patch_artist=True,
        showmeans=True,
        meanprops={"marker": "x", "markeredgecolor": "red"},
    )
    for patch in box["boxes"]:
        patch.set_facecolor("C0")
        patch.set_alpha(0.6)
    ax.set_xticks(range(1, len(PROCESS_COUNTS) + 1), [str(p) for p in PROCESS_COUNTS])
    ax.set_xlabel("количество процессов")
    ax.set_ylabel("время обработки, с")
    ax.set_title(f"Разброс времени обработки, {runs} повторений")
    ax.set_ylim(bottom=0)
    ax.grid(True, axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"graph saved to {path}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=5)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    rows = benchmark(args.runs)
    write_csv(rows, OUT_DIR / "results.csv")
    plot_times(rows, OUT_DIR / "times.png", args.runs)
    plot_boxplot(rows, OUT_DIR / "boxplot.png", args.runs)


if __name__ == "__main__":
    main()
