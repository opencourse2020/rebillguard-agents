"""Pilot CONNECT relay. The upstream TLS session terminates only at OpenAI."""

import asyncio


async def relay(reader, writer):
    while chunk := await reader.read(65536):
        writer.write(chunk)
        await writer.drain()


async def connection(reader, writer):
    upstream = None
    try:
        headers = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        if headers.split(b"\r\n", 1)[0] != b"CONNECT api.openai.com:443 HTTP/1.1":
            writer.write(b"HTTP/1.1 403 Forbidden\r\n\r\n")
            await writer.drain()
            return
        remote, upstream = await asyncio.wait_for(
            asyncio.open_connection("api.openai.com", 443), 5
        )
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await writer.drain()
        pumps = [
            asyncio.create_task(relay(reader, upstream)),
            asyncio.create_task(relay(remote, writer)),
        ]
        try:
            await asyncio.wait(pumps, timeout=60, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for pump in pumps:
                pump.cancel()
            await asyncio.gather(*pumps, return_exceptions=True)
    except (
        OSError,
        TimeoutError,
        ValueError,
        asyncio.IncompleteReadError,
        asyncio.LimitOverrunError,
    ):
        pass
    finally:
        writer.close()
        if upstream:
            upstream.close()


async def main():
    server = await asyncio.start_server(connection, "0.0.0.0", 3128, limit=8192)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
