"""Loopback TCP to Unix socket bridge for isolated model API clients."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path


async def _copy_stream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while True:
        data = await reader.read(65536)
        if not data:
            break
        writer.write(data)
        await writer.drain()
    try:
        writer.write_eof()
        await writer.drain()
    except (AttributeError, OSError, RuntimeError):
        pass


async def _handle_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    socket_path: str,
) -> None:
    unix_writer: asyncio.StreamWriter | None = None
    tasks: set[asyncio.Task] = set()
    try:
        unix_reader, unix_writer = await asyncio.open_unix_connection(socket_path)
        tasks = {
            asyncio.create_task(_copy_stream(reader, unix_writer)),
            asyncio.create_task(_copy_stream(unix_reader, writer)),
        }
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*done, *pending, return_exceptions=True)
    except (OSError, asyncio.CancelledError):
        pass
    finally:
        if unix_writer is not None:
            unix_writer.close()
            await unix_writer.wait_closed()
        writer.close()
        await writer.wait_closed()


async def _run(args: argparse.Namespace) -> int:
    socket_path = Path(args.socket)
    if not socket_path.is_socket():
        raise ValueError(f"model relay Unix socket is unavailable: {socket_path}")

    async def handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _handle_client(reader, writer, str(socket_path))

    server = await asyncio.start_server(handler, host=args.listen_host, port=args.port)
    command = list(args.command or [])
    if command and command[0] == "--":
        command = command[1:]

    async with server:
        if not command:
            await server.serve_forever()
            return 0

        process = await asyncio.create_subprocess_exec(*command)
        try:
            return await process.wait()
        finally:
            server.close()
            await server.wait_closed()
            if process.returncode is None:
                process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=5)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()


def main() -> int:
    parser = argparse.ArgumentParser(prog="outerloop-relay-bridge")
    parser.add_argument("--socket", required=True)
    parser.add_argument("--listen-host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    return asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
