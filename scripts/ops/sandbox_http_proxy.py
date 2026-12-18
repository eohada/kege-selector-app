#!/usr/bin/env python3
"""Forward loopback-published Sandbox ports to fixed internal Web slots."""
import asyncio


TARGETS = {19000: "oristera-sandbox-web", 19001: "oristera-sandbox-standby"}


async def copy(reader, writer):
    try:
        while chunk := await reader.read(65536):
            writer.write(chunk)
            await writer.drain()
    finally:
        if writer.can_write_eof():
            writer.write_eof()


async def forward(reader, writer, target, capacity):
    upstream = None
    async with capacity:
        try:
            remote, upstream = await asyncio.wait_for(asyncio.open_connection(target, 9000), 5)
            await asyncio.gather(copy(reader, upstream), copy(remote, writer))
        except (OSError, TimeoutError, asyncio.CancelledError):
            pass
        finally:
            writer.close()
            if upstream:
                upstream.close()


async def main():
    capacity = asyncio.Semaphore(512)
    servers = []
    for port, target in TARGETS.items():
        async def handler(reader, writer, target=target):
            await forward(reader, writer, target, capacity)
        servers.append(await asyncio.start_server(handler, "0.0.0.0", port))
    async with asyncio.TaskGroup() as tasks:
        for server in servers:
            tasks.create_task(server.serve_forever())


if __name__ == "__main__":
    asyncio.run(main())
