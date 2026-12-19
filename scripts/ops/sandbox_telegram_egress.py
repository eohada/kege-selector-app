#!/usr/bin/env python3
"""A bounded CONNECT relay for the isolated Telegram test bot."""
import ipaddress
import select
import socket
import socketserver
import threading


TARGET = 'api.telegram.org'
MAX_HEADER = 8192


def open_upstream():
    addresses = {entry[4][0] for entry in socket.getaddrinfo(
        TARGET, 443, family=socket.AF_INET, type=socket.SOCK_STREAM)}
    if not addresses:
        raise OSError('No Telegram address')
    for address in addresses:
        ip = ipaddress.IPv4Address(address)
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise OSError('Non-public Telegram address')
    for address in sorted(addresses):
        try:
            # Connect to the checked address without a second DNS lookup.
            return socket.create_connection((address, 443), timeout=8)
        except OSError:
            continue
    raise OSError('Telegram connection failed')


class ConnectHandler(socketserver.BaseRequestHandler):
    def handle(self):
        client = self.request
        client.settimeout(8)
        upstream = None
        established = False
        try:
            header = bytearray()
            while b'\r\n\r\n' not in header and len(header) <= MAX_HEADER:
                chunk = client.recv(min(4096, MAX_HEADER + 1 - len(header)))
                if not chunk:
                    return
                header.extend(chunk)
            end = header.find(b'\r\n\r\n')
            if end < 0 or end + 4 > MAX_HEADER:
                client.sendall(b'HTTP/1.1 431 Request Header Fields Too Large\r\nConnection: close\r\n\r\n')
                return
            first = bytes(header[:end]).split(b'\r\n', 1)[0].split(b' ')
            if (len(first) != 3 or first[0] != b'CONNECT' or first[1].lower() != b'api.telegram.org:443'
                    or first[2] not in {b'HTTP/1.0', b'HTTP/1.1'}):
                client.sendall(b'HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n')
                return
            upstream = open_upstream()
            upstream.settimeout(8)
            client.sendall(b'HTTP/1.1 200 Connection Established\r\n\r\n')
            established = True
            if header[end + 4:]:
                upstream.sendall(header[end + 4:])
            while True:
                readable, _, _ = select.select([client, upstream], [], [], 75)
                if not readable:
                    return
                for source in readable:
                    data = source.recv(65536)
                    if not data:
                        return
                    (upstream if source is client else client).sendall(data)
        except (OSError, ValueError):
            if not established:
                try:
                    client.sendall(b'HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n')
                except OSError:
                    pass
        finally:
            if upstream is not None:
                upstream.close()


class RelayServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 16

    def __init__(self, address):
        self.slots = threading.BoundedSemaphore(16)
        super().__init__(address, ConnectHandler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Never log proxy requests, addresses or credentials.
        pass


if __name__ == '__main__':
    with RelayServer(('0.0.0.0', 3128)) as server:
        server.serve_forever()
