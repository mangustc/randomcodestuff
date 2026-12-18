import asyncio
import aiohttp
from adaptive import AdaptiveManager
from emulators import start_emulators, stop_emulators
from gateway import start_gateway


def test_sliding_window_limit():
    async def run():
        mgr = AdaptiveManager(window_size=20)
        for _ in range(30):
            await mgr.record("api1", True, 50.0, initial_concurrency=3)
        assert len(mgr._states["api1"]["history"]) == 20

    asyncio.run(run())


def test_high_error_rate_decreases_concurrency():
    async def run():
        mgr = AdaptiveManager(min_concurrency=1, max_concurrency=6, adjust_every=3)
        for _ in range(9):
            await mgr.record("api1", False, 100.0, initial_concurrency=3)
        assert mgr.get_stats(["api1"])["api1"]["adjusted_concurrency"] == 1

    asyncio.run(run())


def test_high_latency_decreases_concurrency():
    async def run():
        mgr = AdaptiveManager(min_concurrency=1, max_concurrency=6, slow_ms_threshold=2000.0, adjust_every=3)
        for _ in range(9):
            await mgr.record("api1", True, 3500.0, initial_concurrency=3)
        assert mgr.get_stats(["api1"])["api1"]["adjusted_concurrency"] == 1

    asyncio.run(run())


def test_fast_successes_increase_up_to_max():
    async def run():
        mgr = AdaptiveManager(min_concurrency=1, max_concurrency=5, adjust_every=3)
        for _ in range(15):
            await mgr.record("api1", True, 80.0, initial_concurrency=3)
        assert mgr.get_stats(["api1"])["api1"]["adjusted_concurrency"] == 5

    asyncio.run(run())


def test_independent_per_api_stats():
    async def run():
        mgr = AdaptiveManager(min_concurrency=1, max_concurrency=5, adjust_every=3)
        for _ in range(6):
            await mgr.record("api1", True, 50.0, initial_concurrency=3)
            await mgr.record("api2", False, 100.0, initial_concurrency=3)
        stats = mgr.get_stats()
        assert stats["api1"]["adjusted_concurrency"] == 5
        assert stats["api2"]["adjusted_concurrency"] == 1
        assert stats["api1"]["success_rate"] == 1.0
        assert stats["api2"]["success_rate"] == 0.0

    asyncio.run(run())


def test_gateway_end_to_end_strategies():
    async def run():
        emulators = await start_emulators()
        gateway_runner, _ = await start_gateway(port=8000)
        urls = [
            "http://127.0.0.1:8001/data",
            "http://127.0.0.1:8001/status",
            "http://127.0.0.1:8001/info",
            "http://127.0.0.1:8002/data",
            "http://127.0.0.1:8003/info",
        ]
        try:
            async with aiohttp.ClientSession() as session:
                for strategy in ("fixed", "timeout_race", "adaptive"):
                    async with session.post(
                        "http://127.0.0.1:8000/aggregate",
                        json={"urls": urls, "strategy": strategy, "max_concurrent": 3, "timeout_sec": 5},
                    ) as resp:
                        assert resp.status == 200
                        body = await resp.json()

                    assert "request_id" in body
                    assert len(body["results"]) == 5
                    assert body["summary"]["total"] == 5
                    assert body["summary"]["successful"] == 5
                    assert body["summary"]["failed"] == 0
                    assert body["summary"]["strategy_used"] == strategy

                    if strategy == "adaptive":
                        assert "127.0.0.1:8001" in body["adaptive_stats"]
                        assert body["adaptive_stats"]["127.0.0.1:8001"]["adjusted_concurrency"] == 4
                    else:
                        assert body["adaptive_stats"] == {}

                by_url = {r["url"]: r["data"] for r in body["results"]}
                assert by_url["http://127.0.0.1:8001/data"] == {"cars": ["Volkswagen", "Mercedes"]}
                assert by_url["http://127.0.0.1:8001/status"] == {"status": "good", "mood": "happy"}
                assert by_url["http://127.0.0.1:8001/info"] == {"name": "API1", "port": "8001"}
                assert by_url["http://127.0.0.1:8002/data"] == {"cars": ["Toyota", "Honda"]}
                assert by_url["http://127.0.0.1:8003/info"] == {"name": "API3", "port": "8003"}
        finally:
            await gateway_runner.cleanup()
            await stop_emulators(emulators)

    asyncio.run(run())
