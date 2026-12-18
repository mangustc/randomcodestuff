import asyncio
import time
import uuid
from urllib.parse import urlparse
import aiohttp
from aiohttp import web
from adaptive import AdaptiveManager


def create_gateway_app(adaptive_manager: AdaptiveManager | None = None) -> web.Application:
    manager = adaptive_manager or AdaptiveManager()
    app = web.Application()
    app["adaptive_manager"] = manager

    async def on_startup(app: web.Application) -> None:
        app["client_session"] = aiohttp.ClientSession()

    async def on_cleanup(app: web.Application) -> None:
        await app["client_session"].close()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)

    async def aggregate(request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON"}, status=400)

        urls = body.get("urls") or body.get("url") or []
        if not isinstance(urls, list) or not urls or not all(isinstance(u, str) for u in urls):
            return web.json_response({"error": "urls must be a non-empty list of strings"}, status=400)

        strategy = body.get("strategy") or body.get("stategy") or "fixed"
        if strategy not in {"fixed", "timeout_race", "adaptive"}:
            return web.json_response({"error": "Invalid strategy"}, status=400)

        max_concurrent = max(1, int(body.get("max_concurrent", 3)))
        timeout_sec = float(body.get("timeout_sec", 5))

        session: aiohttp.ClientSession = request.app["client_session"]
        fixed_sem = asyncio.Semaphore(max_concurrent) if strategy == "fixed" else None
        active = 0
        peak_concurrent = 0
        t_total = time.perf_counter()

        async def do_fetch(url: str) -> tuple[dict, bool]:
            nonlocal active, peak_concurrent
            active += 1
            if active > peak_concurrent:
                peak_concurrent = active
            t0 = time.perf_counter()
            try:
                timeout = aiohttp.ClientTimeout(total=timeout_sec)
                async with session.get(url, timeout=timeout) as resp:
                    elapsed_ms = round((time.perf_counter() - t0) * 1000)
                    if 200 <= resp.status < 300:
                        data = await resp.json()
                        return {"url": url, "status": resp.status, "data": data, "elapsed_ms": elapsed_ms}, True
                    return {
                        "url": url,
                        "status": resp.status,
                        "error": resp.reason or "HTTP Error",
                        "elapsed_ms": elapsed_ms,
                    }, False
            except (TimeoutError, asyncio.TimeoutError):
                elapsed_ms = round((time.perf_counter() - t0) * 1000)
                return {"url": url, "timeout": True, "elapsed_ms": elapsed_ms}, False
            except aiohttp.ClientError as exc:
                elapsed_ms = round((time.perf_counter() - t0) * 1000)
                return {"url": url, "status": 0, "error": str(exc), "elapsed_ms": elapsed_ms}, False
            finally:
                active -= 1

        async def run_one(url: str) -> tuple[dict, bool]:
            api_key = urlparse(url).netloc or url
            if strategy == "fixed":
                async with fixed_sem:
                    return await do_fetch(url)
            if strategy == "adaptive":
                limiter = manager.get_limiter(api_key, max_concurrent)
                async with limiter:
                    res, ok = await do_fetch(url)
                await manager.record(api_key, ok, float(res["elapsed_ms"]), max_concurrent)
                return res, ok
            return await do_fetch(url)

        outcomes = await asyncio.gather(*(run_one(u) for u in urls))
        results = [r for r, _ in outcomes]
        successful = sum(1 for _, ok in outcomes if ok)
        total_time_ms = round((time.perf_counter() - t_total) * 1000)

        api_keys = list(dict.fromkeys(urlparse(u).netloc or u for u in urls))
        adaptive_stats = manager.get_stats(api_keys) if strategy == "adaptive" else {}

        return web.json_response(
            {
                "request_id": str(uuid.uuid4()),
                "results": results,
                "summary": {
                    "total": len(urls),
                    "successful": successful,
                    "failed": len(urls) - successful,
                    "total_time_ms": total_time_ms,
                    "strategy_used": strategy,
                    "concurrent_used": peak_concurrent,
                },
                "adaptive_stats": adaptive_stats,
            }
        )

    app.router.add_post("/aggregate", aggregate)
    return app


async def start_gateway(
    host: str = "127.0.0.1",
    port: int = 8000,
    adaptive_manager: AdaptiveManager | None = None,
) -> tuple[web.AppRunner, AdaptiveManager]:
    manager = adaptive_manager or AdaptiveManager()
    runner = web.AppRunner(create_gateway_app(manager))
    await runner.setup()
    await web.TCPSite(runner, host, port).start()
    return runner, manager
