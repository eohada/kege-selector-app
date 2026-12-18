#!/usr/bin/env python3
"""Forward Sandbox connections only to the shared PostgreSQL listener."""
import asyncio


async def copy(reader, writer):
    try:
        while chunk := await reader.read(65536):
            writer.write(chunk)
            await writer.drain()
    finally:
        if writer.can_write_eof():
            writer.write_eof()


async def handle(reader, writer):
    upstream = None
    try:
        remote, upstream = await asyncio.wait_for(asyncio.open_connection("db", 5432), 5)
        await asyncio.gather(copy(reader, upstream), copy(remote, writer))
    except (OSError, TimeoutError, asyncio.CancelledError):
        pass
    finally:
        writer.close()
        if upstream:
            upstream.close()


async def main():
    server = await asyncio.start_server(handle, "0.0.0.0", 5432, limit=65536)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
