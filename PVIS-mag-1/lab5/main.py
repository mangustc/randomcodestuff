import asyncio
import sys
import cli
from emulators import start_emulators, stop_emulators
from gateway import start_gateway


async def serve() -> None:
    emulators = await start_emulators()
    gateway_runner, _ = await start_gateway(port=8000)
    print("Gateway running on http://127.0.0.1:8000/aggregate (emulators on 8001-8003)")
    try:
        await asyncio.Event().wait()
    finally:
        await gateway_runner.cleanup()
        await stop_emulators(emulators)


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "test":
        cli.main(sys.argv[2:])
    elif len(sys.argv) > 1 and sys.argv[1] == "serve":
        try:
            asyncio.run(serve())
        except KeyboardInterrupt:
            pass
    else:
        print("Usage: python main.py [test --scenario all --repeats 10 --output results/ | serve]")
        sys.exit(1)


if __name__ == "__main__":
    main()
