import argparse
import asyncio
import csv
import json
from pathlib import Path
import aiohttp
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from emulators import APIS, start_emulators, stop_emulators
from gateway import start_gateway

STRATEGIES = ["fixed", "timeout_race", "adaptive"]
ENDPOINTS = ["/data", "/status", "/info"]


def build_urls(scenario: str) -> list[str]:
    urls = []
    for _, port, _ in APIS:
        suffix = ""
        if scenario == "slow" and port == 8002:
            suffix = "?scenario=slow"
        elif scenario == "unstable" and port in (8002, 8003):
            suffix = "?scenario=unstable"
        for ep in ENDPOINTS:
            urls.append(f"http://127.0.0.1:{port}{ep}{suffix}")
    return urls


def save_charts(records: list[dict], output_dir: Path) -> None:
    scenarios = list(dict.fromkeys(r["scenario"] for r in records))
    x = list(range(len(scenarios)))
    width = 0.8 / len(STRATEGIES)

    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    for i, strat in enumerate(STRATEGIES):
        vals = [
            next(r["avg_time_ms"] for r in records if r["scenario"] == sc and r["strategy"] == strat)
            for sc in scenarios
        ]
        positions = [pos + (i - (len(STRATEGIES) - 1) / 2) * width for pos in x]
        ax.bar(positions, vals, width, color=f"C{i}", alpha=0.6, edgecolor=f"C{i}", label=strat)
    ax.set_xticks(x, scenarios)
    ax.set_xlabel("сценарий")
    ax.set_ylabel("среднее время выполнения, мс")
    ax.set_title("Среднее время выполнения по стратегиям и сценариям")
    ax.set_ylim(bottom=0)
    ax.grid(True, axis="y", alpha=0.3)
    ax.legend(title="стратегия")
    fig.tight_layout()
    fig.savefig(output_dir / "avg_time_comparison.png", dpi=150)
    plt.close(fig)

    unstable_adaptive = next(
        (r for r in records if r["scenario"] == "unstable" and r["strategy"] == "adaptive"),
        None,
    )
    if unstable_adaptive and unstable_adaptive["concurrency_history"]:
        fig, ax = plt.subplots(figsize=(7.5, 4.5))
        history = unstable_adaptive["concurrency_history"]
        iters = list(range(1, len(history) + 1))
        api_labels = {f"127.0.0.1:{p}": f"{name} ({p})" for name, p, _ in APIS}
        api_keys = sorted(history[0].keys())
        for key in api_keys:
            series = [step.get(key, 0) for step in history]
            ax.plot(iters, series, marker="o", label=api_labels.get(key, key))
        ax.set_xticks(iters)
        ax.set_xlabel("номер итерации")
        ax.set_ylabel("значение concurrency")
        ax.set_title("Изменение concurrency во времени (adaptive, сценарий unstable)")
        ax.set_ylim(bottom=0)
        ax.grid(True, alpha=0.3)
        ax.legend(title="сервис")
        fig.tight_layout()
        fig.savefig(output_dir / "adaptive_concurrency_scenario_c.png", dpi=150)
        plt.close(fig)

    fig, ax = plt.subplots(figsize=(8.5, 4.5))
    labels = [f"{r['scenario']}\n{r['strategy']}" for r in records]
    succ = [r["successful"] for r in records]
    fail = [r["failed"] for r in records]
    pos = list(range(len(records)))
    w = 0.35
    ax.bar([p - w / 2 for p in pos], succ, w, color="C2", alpha=0.6, edgecolor="C2", label="успешные")
    ax.bar([p + w / 2 for p in pos], fail, w, color="C3", alpha=0.6, edgecolor="C3", label="неудачные")
    ax.set_xticks(pos, labels, fontsize=8)
    ax.set_xlabel("сценарий и стратегия")
    ax.set_ylabel("число запросов")
    ax.set_title("Успешные и неудачные запросы по сценариям и стратегиям")
    ax.set_ylim(bottom=0)
    ax.grid(True, axis="y", alpha=0.3)
    ax.legend(title="результат")
    fig.tight_layout()
    fig.savefig(output_dir / "success_failed_requests.png", dpi=150)
    plt.close(fig)


async def run_tests(args: argparse.Namespace) -> None:
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    scenarios = ["stable", "slow", "unstable"] if args.scenario == "all" else [args.scenario]

    emulators = await start_emulators()
    gateway_runner, manager = await start_gateway(port=8000)
    records: list[dict] = []

    try:
        async with aiohttp.ClientSession() as session:
            for scenario in scenarios:
                urls = build_urls(scenario)
                for strategy in STRATEGIES:
                    if strategy == "adaptive":
                        manager.reset()

                    times: list[int] = []
                    successful = 0
                    failed = 0
                    timeouts = 0
                    concurrency_history: list[dict] = []

                    for _ in range(args.repeats):
                        payload = {
                            "urls": urls,
                            "strategy": strategy,
                            "max_concurrent": args.max_concurrent,
                            "timeout_sec": args.timeout,
                        }
                        async with session.post("http://127.0.0.1:8000/aggregate", json=payload) as resp:
                            data = await resp.json()

                        summary = data["summary"]
                        times.append(summary["total_time_ms"])
                        successful += summary["successful"]
                        failed += summary["failed"]
                        timeouts += sum(1 for item in data["results"] if item.get("timeout"))
                        if strategy == "adaptive":
                            concurrency_history.append(
                                {k: v["adjusted_concurrency"] for k, v in data["adaptive_stats"].items()}
                            )

                    adaptation = {}
                    if concurrency_history:
                        first, last = concurrency_history[0], concurrency_history[-1]
                        adaptation = {k: f"{first.get(k)}->{last.get(k)}" for k in last}

                    records.append(
                        {
                            "scenario": scenario,
                            "strategy": strategy,
                            "repeats": args.repeats,
                            "total_time_ms": sum(times),
                            "avg_time_ms": round(sum(times) / len(times), 1),
                            "successful": successful,
                            "failed": failed,
                            "timeouts": timeouts,
                            "adaptation": adaptation,
                            "concurrency_history": concurrency_history,
                        }
                    )
    finally:
        await gateway_runner.cleanup()
        await stop_emulators(emulators)

    (output_dir / "results.json").write_text(json.dumps(records, indent=2), encoding="utf-8")

    with (output_dir / "results.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "scenario",
                "strategy",
                "repeats",
                "total_time_ms",
                "avg_time_ms",
                "successful",
                "failed",
                "timeouts",
                "adaptation",
            ],
        )
        writer.writeheader()
        for r in records:
            row = {k: r[k] for k in writer.fieldnames}
            row["adaptation"] = json.dumps(r["adaptation"])
            writer.writerow(row)

    save_charts(records, output_dir)

    print(f"{'Scenario':<10} {'Strategy':<13} {'Total(ms)':<10} {'Avg(ms)':<9} {'OK':<5} {'Fail':<5} {'Timeout':<8} {'Adaptation'}")
    for r in records:
        print(
            f"{r['scenario']:<10} {r['strategy']:<13} {r['total_time_ms']:<10} "
            f"{r['avg_time_ms']:<9} {r['successful']:<5} {r['failed']:<5} {r['timeouts']:<8} {r['adaptation']}"
        )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", choices=["stable", "slow", "unstable", "all"], default="all")
    parser.add_argument("--repeats", type=int, default=10)
    parser.add_argument("--output", default="results")
    parser.add_argument("--max-concurrent", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=5.0)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    asyncio.run(run_tests(parse_args(argv)))


if __name__ == "__main__":
    main()
