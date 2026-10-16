"""Run in a separate terminal or container. Jobs are leased from the database."""
import argparse
import asyncio

from .ingestion import run_once
from .main import create_app


async def main(once: bool):
    app = create_app()
    try:
        while True:
            worked = await run_once(app)
            if once:
                break
            if not worked:
                await asyncio.sleep(1)
    finally:
        await app.state.engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    try:
        asyncio.run(main(args.once))
    except KeyboardInterrupt:
        pass
