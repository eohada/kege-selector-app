#!/usr/bin/env python3
"""Forward Sandbox connections only to the shared PostgreSQL listener."""
import asyncio
import struct


PROTOCOL_V3 = 196608
ENCRYPTION_REQUESTS = {80877103, 80877104}


def allowed_startup(packet):
    if len(packet) < 8 or struct.unpack("!I", packet[4:8])[0] != PROTOCOL_V3:
        return False
    fields = packet[8:].split(b"\0")
    if len(fields) < 4 or fields[-2:] != [b"", b""] or len(fields[:-2]) % 2:
        return False
    pairs = list(zip(fields[:-2:2], fields[1:-2:2]))
    values = dict(pairs)
    return (len(values) == len(pairs) and b"replication" not in values
            and values.get(b"user") == b"boostudy_sandbox_runtime"
            and values.get(b"database") in {b"boostudy_sandbox", b"boostudy_sandbox_stage_ra092"})


async def startup(reader, writer):
    for _ in range(3):
        header = await asyncio.wait_for(reader.readexactly(4), 5)
        length = struct.unpack("!I", header)[0]
        if not 8 <= length <= 8192:
            return None
        body = await asyncio.wait_for(reader.readexactly(length - 4), 5)
        code = struct.unpack("!I", body[:4])[0]
        if length == 8 and code in ENCRYPTION_REQUESTS:
            # The private Docker network is the transport boundary. Reject
            # encryption negotiation so the database and role can be checked.
            writer.write(b"N")
            await writer.drain()
            continue
        packet = header + body
        return packet if allowed_startup(packet) else None
    return None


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
        packet = await startup(reader, writer)
        if packet is None:
            return
        remote, upstream = await asyncio.wait_for(asyncio.open_connection("db", 5432), 5)
        upstream.write(packet)
        await upstream.drain()
        await asyncio.gather(copy(reader, upstream), copy(remote, writer))
    except (OSError, TimeoutError, asyncio.IncompleteReadError, asyncio.CancelledError):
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
