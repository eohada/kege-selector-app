import asyncio
import socket
import threading

import pytest
from telegram.request import HTTPXRequest

from scripts.ops import sandbox_telegram_egress as relay


def test_relay_rejects_other_destinations_and_forwards_only_telegram(monkeypatch):
    calls = []

    def upstream():
        calls.append(True)
        local, peer = socket.socketpair()

        def echo():
            with peer:
                data = peer.recv(1024)
                peer.sendall(data)

        threading.Thread(target=echo, daemon=True).start()
        return local

    monkeypatch.setattr(relay, 'open_upstream', upstream)
    with relay.RelayServer(('127.0.0.1', 0)) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for request in (b'CONNECT example.org:443 HTTP/1.1', b'GET http://api.telegram.org/ HTTP/1.1',
                            b'CONNECT api.telegram.org:80 HTTP/1.1', b'CONNECT api.telegram.org.evil:443 HTTP/1.1'):
                with socket.create_connection(server.server_address, timeout=2) as client:
                    client.sendall(request + b'\r\n\r\n')
                    assert b'403' in client.recv(1024)
            assert not calls
            with socket.create_connection(server.server_address, timeout=2) as client:
                client.sendall(b'CONNECT api.telegram.org:443 HTTP/1.1\r\n\r\n')
                assert b'200' in client.recv(1024)
                client.sendall(b'synthetic payload')
                assert client.recv(1024) == b'synthetic payload'
            assert len(calls) == 1
        finally:
            server.shutdown()
            thread.join(timeout=3)


def test_relay_rejects_private_or_mixed_dns_results(monkeypatch):
    def address(ip):
        return (socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 443))

    monkeypatch.setattr(relay.socket, 'getaddrinfo', lambda *args, **kwargs: [address('8.8.8.8'), address('127.0.0.1')])
    monkeypatch.setattr(relay.socket, 'create_connection', lambda *args, **kwargs: pytest.fail('Unsafe connection'))
    with pytest.raises(OSError, match='Non-public'):
        relay.open_upstream()


def test_poller_uses_proxy_for_both_telegram_requests(monkeypatch):
    import app.telegram.webhook as webhook

    requests = []

    def request():
        instance = HTTPXRequest(proxy='http://127.0.0.1:3128')
        requests.append(instance)
        return instance

    monkeypatch.setattr(webhook, '_build_request', request)
    monkeypatch.setattr(webhook, '_register_handlers', lambda application: None)
    application = webhook._build_application(token='123456789:' + 'A' * 35, proxy_updates=True)
    assert application.updater is None
    assert application.bot._request == (requests[1], requests[0])

    async def close():
        for request in requests:
            await request.shutdown()

    asyncio.run(close())


def test_telegram_request_configures_an_http_proxy(monkeypatch):
    import app.telegram.webhook as webhook

    monkeypatch.setattr(webhook, 'telegram_proxy_parts', lambda: {
        'url': 'http://oristera-telegram-egress:3128', 'auth': None})
    request = webhook._build_request()
    try:
        assert any(type(transport._pool).__name__ == 'AsyncHTTPProxy'
                   for transport in request._client._mounts.values() if transport is not None)
    finally:
        asyncio.run(request.shutdown())
