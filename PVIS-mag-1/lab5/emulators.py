import asyncio
import random
from aiohttp import web

APIS = [
    ("API1", 8001, ["Volkswagen", "Mercedes"]),
    ("API2", 8002, ["Toyota", "Honda"]),
    ("API3", 8003, ["Ford", "Chevrolet"]),
]


def _make_app(name: str, port: int, cars: list[str]) -> web.Application:
    async def _respond(request: web.Request, payload: dict) -> web.Response:
        scenario = request.query.get("scenario", "stable")
        if scenario == "slow":
            await asyncio.sleep(random.uniform(4.0, 6.0))
        else:
            await asyncio.sleep(random.uniform(0.02, 0.15))
            if scenario == "unstable" and random.random() < 0.4:
                status = random.choice([500, 503])
                msg = "Internal Server Error" if status == 500 else "Service Unavailable"
                return web.json_response({"error": msg}, status=status)
        return web.json_response(payload)

    async def handle_data(request: web.Request) -> web.Response:
        return await _respond(request, {"cars": cars})

    async def handle_status(request: web.Request) -> web.Response:
        return await _respond(request, {"status": "good", "mood": "happy"})

    async def handle_info(request: web.Request) -> web.Response:
        return await _respond(request, {"name": name, "port": str(port)})

    app = web.Application()
    app.router.add_get("/data", handle_data)
    app.router.add_get("/status", handle_status)
    app.router.add_get("/info", handle_info)
    return app


async def start_emulators(host: str = "127.0.0.1") -> list[web.AppRunner]:
    runners: list[web.AppRunner] = []
    for name, port, cars in APIS:
        runner = web.AppRunner(_make_app(name, port, cars))
        await runner.setup()
        await web.TCPSite(runner, host, port).start()
        runners.append(runner)
    return runners


async def stop_emulators(runners: list[web.AppRunner]) -> None:
    for runner in runners:
        await runner.cleanup()
