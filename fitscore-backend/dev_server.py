"""Run the API on Windows and Linux.

This Windows build of Python 3.10 fails on socket accept with the proactor
event loop (WinError 10014). The selector loop does not get that error, so
the server is given its own event loop here.

Usage: python dev_server.py     (PORT and HOST can be set in the env)
"""

import asyncio
import os
import sys

import uvicorn

from env_path import load_env

load_env()


def main():
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    config = uvicorn.Config(
        "main:app",
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
        log_level=os.getenv("LOG_LEVEL", "info"),
        loop="none",
    )

    server = uvicorn.Server(config)

    try:
        loop.run_until_complete(server.serve())
    finally:
        loop.close()


if __name__ == "__main__":
    main()
