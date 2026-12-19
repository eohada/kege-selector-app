import asyncio
import socket
import ssl
import threading
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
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


def test_relay_preserves_verified_tls_to_telegram(monkeypatch, tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'api.telegram.org')])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
            .not_valid_after(now + timedelta(minutes=5))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName('api.telegram.org')]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    cert_path, key_path = tmp_path / 'cert.pem', tmp_path / 'key.pem'
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    key_path.chmod(0o600)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert_path, key_path)
    workers = []

    def upstream():
        local, peer = socket.socketpair()

        def respond():
            with context.wrap_socket(peer, server_side=True) as tls:
                assert b'GET /test ' in tls.recv(4096)
                tls.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK')

        worker = threading.Thread(target=respond, daemon=True)
        workers.append(worker)
        worker.start()
        return local

    monkeypatch.setattr(relay, 'open_upstream', upstream)
    with relay.RelayServer(('127.0.0.1', 0)) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            response = httpx.get('https://api.telegram.org/test',
                                 proxy=f'http://127.0.0.1:{server.server_address[1]}',
                                 verify=ssl.create_default_context(cafile=str(cert_path)), trust_env=False, timeout=5)
            assert response.status_code == 200 and response.text == 'OK'
        finally:
            server.shutdown()
            thread.join(timeout=3)
            for worker in workers:
                worker.join(timeout=3)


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
