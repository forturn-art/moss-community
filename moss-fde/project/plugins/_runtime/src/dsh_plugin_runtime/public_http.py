"""Bounded public material reads, with validated and pinned network addresses.

This is for untrusted material URLs, not administrator-configured endpoints.
No proxy, cookies, credentials, connection retries or automatic decompression.
"""
from __future__ import annotations

import http.client
import ipaddress
import math
import socket
import ssl
import threading
import time
from urllib.parse import urljoin, urlsplit

from .browser_skill import BrowserSkillError, public_url


class PublicHTTPError(ValueError):
    """Safe error code: never includes URLs, remote text or local paths."""


def _public_address(value):
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        raise PublicHTTPError('public_http_nonpublic_address') from None
    if (not address.is_global or address.is_multicast or address.is_reserved
            or address.is_loopback or address.is_link_local or address.is_unspecified
            or getattr(address, 'scope_id', None)):
        raise PublicHTTPError('public_http_nonpublic_address')
    # Transition addresses must not encode a nonpublic IPv4 destination.
    embedded = getattr(address, 'ipv4_mapped', None) or getattr(address, 'sixtofour', None)
    if embedded is not None:
        _public_address(str(embedded))
    teredo = getattr(address, 'teredo', None)
    if teredo:
        for embedded in teredo:
            _public_address(str(embedded))
    return address


def _url(value):
    try:
        parsed = urlsplit(public_url(value))
        if parsed.username is not None or parsed.password is not None:
            raise ValueError()
        host = parsed.hostname.rstrip('.').encode('idna').decode('ascii')
        # Do not allow a zone/scope id or escaped hostname to reach a resolver.
        if '%' in host:
            raise ValueError()
        port = parsed.port or (443 if parsed.scheme == 'https' else 80)
        target = parsed.path or '/'
        if parsed.query:
            target += '?' + parsed.query
        target.encode('ascii')
        return parsed.scheme, host, port, target
    except (BrowserSkillError, ValueError, UnicodeError):
        raise PublicHTTPError('public_http_invalid_url') from None


def _remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise PublicHTTPError('public_http_timeout')
    return seconds


def _resolve(host, port, deadline):
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        addresses = [_public_address(str(literal))]
    else:
        done = threading.Event()
        result = []

        def run():
            try:
                result.append(socket.getaddrinfo(host, port, socket.AF_UNSPEC,
                                                socket.SOCK_STREAM, socket.IPPROTO_TCP))
            except OSError:
                result.append(None)
            finally:
                done.set()

        # A platform resolver cannot be interrupted safely; its late result is
        # discarded and has no path to open a connection or finish this request.
        threading.Thread(target=run, daemon=True).start()
        if not done.wait(_remaining(deadline)):
            raise PublicHTTPError('public_http_timeout')
        _remaining(deadline)
        if not result or not result[0]:
            raise PublicHTTPError('public_http_dns_failed')
        addresses = []
        for family, kind, protocol, _, sockaddr in result[0]:
            if family not in (socket.AF_INET, socket.AF_INET6) or kind != socket.SOCK_STREAM:
                raise PublicHTTPError('public_http_dns_failed')
            addresses.append(_public_address(sockaddr[0]))
    # Validate every DNS answer before picking one; never retry via another IP.
    address = addresses[0]
    if address.version == 6:
        return socket.AF_INET6, (str(address), port, 0, 0)
    return socket.AF_INET, (str(address), port)


def resolve_public_https_address(url: str, *, timeout: float = 3) -> str:
    """Resolve a public HTTPS endpoint to one validated IP for a pinned transport."""
    scheme, host, port, _ = _url(url)
    if scheme != 'https' or port != 443:
        raise PublicHTTPError('public_http_invalid_url')
    _, address = _resolve(host, port, time.monotonic() + timeout)
    return address[0]


class _ConnectionDeadline:
    """Own sockets through connect, TLS wrapping and HTTP file-object reads."""
    def __init__(self, deadline):
        self.deadline = deadline
        self.lock = threading.Lock()
        self.sockets = []
        self.expired = False
        self.finished = False
        self.timer = threading.Timer(_remaining(deadline), self._expire)
        self.timer.daemon = True
        self.timer.start()

    @staticmethod
    def _close(sock):
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        finally:
            sock.close()

    def _expire(self):
        with self.lock:
            if self.finished:
                return
            self.expired = True
            sockets = tuple(self.sockets)
        # shutdown interrupts blocked reads even when HTTPResponse owns a
        # makefile reference and HTTPConnection has already detached its sock.
        for sock in sockets:
            self._close(sock)

    def track(self, sock):
        with self.lock:
            expired = self.expired or self.finished
            if not expired:
                self.sockets.append(sock)
        if expired:
            self._close(sock)
            raise PublicHTTPError('public_http_timeout')
        sock.settimeout(_remaining(self.deadline))

    def close(self):
        with self.lock:
            self.finished = True
            sockets, self.sockets = tuple(self.sockets), []
        self.timer.cancel()
        for sock in sockets:
            self._close(sock)


def fetch_public_bytes(url, *, timeout=120, max_bytes=50*1024*1024, max_redirects=5):
    """GET public HTTP(S) material within one total time and response-size limit.

    DNS and each redirect are checked separately; only verified numeric IPs
    reach connect(). HTTPS verifies the original hostname with default trust.
    Raises PublicHTTPError with a safe code. No local-file fallback is allowed.
    """
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout) or timeout <= 0
            or type(max_bytes) is not int or max_bytes < 0
            or type(max_redirects) is not int or max_redirects < 0):
        raise PublicHTTPError('public_http_invalid_limit')
    deadline = time.monotonic() + timeout
    for redirect in range(max_redirects + 1):
        scheme, host, port, target = _url(url)
        family, address = _resolve(host, port, deadline)
        guard = _ConnectionDeadline(deadline)
        connection = response = None
        try:
            sock = socket.socket(family, socket.SOCK_STREAM, socket.IPPROTO_TCP)
            guard.track(sock)
            sock.connect(address)
            if scheme == 'https':
                context = ssl.create_default_context()
                sock = context.wrap_socket(sock, server_hostname=host,
                                           do_handshake_on_connect=False)
                guard.track(sock)
                sock.do_handshake()
            _remaining(deadline)
            # Supplying a connected socket avoids HTTPConnection's hostname
            # resolution. auto_open=False prevents any reconnect after closure.
            connection = http.client.HTTPConnection(host, port, timeout=_remaining(deadline))
            connection.auto_open = 0
            connection.sock = sock
            authority = '[' + host + ']' if ':' in host else host
            if port != (443 if scheme == 'https' else 80):
                authority += ':' + str(port)
            connection.request('GET', target, headers={
                'Host': authority,
                'User-Agent': 'DSH-Public-Material/1', 'Accept-Encoding': 'identity',
                'Connection': 'close'})
            response = connection.getresponse()
            _remaining(deadline)
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader('Location')
                if not location:
                    raise PublicHTTPError('public_http_invalid_redirect')
                if redirect >= max_redirects:
                    raise PublicHTTPError('public_http_redirect_limit')
                url = urljoin(url, location)
                continue
            if not 200 <= response.status < 300:
                raise PublicHTTPError(f'public_http_status_{response.status}')
            data = response.read(max_bytes + 1)
            _remaining(deadline)
            if len(data) > max_bytes:
                raise PublicHTTPError('public_http_too_large')
            return data
        except PublicHTTPError:
            raise
        except (OSError, http.client.HTTPException, ValueError) as exc:
            if guard.expired or time.monotonic() >= deadline or isinstance(exc, TimeoutError):
                raise PublicHTTPError('public_http_timeout') from None
            if isinstance(exc, ssl.SSLError):
                raise PublicHTTPError('public_http_tls_failed') from None
            raise PublicHTTPError('public_http_request_failed') from None
        finally:
            guard.close()
            if response is not None:
                response.close()
            if connection is not None:
                connection.close()
    raise PublicHTTPError('public_http_redirect_limit')
