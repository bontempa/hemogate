"""Run the release binary against HTTPS and two veths, entirely in new netns."""
import contextlib
import http.client
import http.server
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess as sp
import sys
import tempfile
import threading
import time


SCRIPT = str(Path(__file__).resolve())
IP = '192.168.77.1'
PEER = '192.168.77.2'
SECOND = '192.168.77.3'
OFF_NET = '10.77.0.2'
WRONG_DEVICE = '192.168.77.4'
PORT = 19443
NAME = 'dock.test'
AUTHORITY = f'{NAME}:{PORT}'


def run(*argv, **kwargs):
    return sp.run(argv, check=True, timeout=10, **kwargs)


class Backend(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.server.seen.append((self.path, self.headers.get('Host'), self.headers.get('X-Forwarded-For')))
        status, body = {
            '/': (200, b'fixture setup page'),
            '/passkey/status': (200, b'{"setup":true}'),
            '/api/job': (401, b'unsigned'),
        }[self.path]
        self.send_response(status)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def probe(source, target, port, cert, path, authority, sni):
    try:
        conn = socket.create_connection((target, int(port)), 0.8, source_address=(source, 0))
    except (ConnectionRefusedError, TimeoutError):
        return 'tcp-denied'
    with conn:
        if not cert:
            return 'tcp-ok'
        ctx = ssl.create_default_context(cafile=cert)
        try:
            tls = ctx.wrap_socket(conn, server_hostname=sni)
        except (ConnectionResetError, ssl.SSLError):
            return 'tls-denied'
        with tls:
            tls.sendall(f'GET {path} HTTP/1.1\r\nHost: {authority}\r\n'
                        'X-Forwarded-For: 203.0.113.1\r\nConnection: close\r\n\r\n'.encode())
            response = http.client.HTTPResponse(tls)
            response.begin()
            return [response.status, response.read().decode()]


@contextlib.contextmanager
def process(*argv):
    proc = sp.Popen(argv)
    try:
        yield proc
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def inside(binary):
    links = run('ip', '-j', 'link', capture_output=True).stdout
    assert [x['ifname'] for x in json.loads(links)] == ['lo'], 'requires a fresh network namespace'
    own_net = os.readlink('/proc/self/ns/net')
    with process('unshare', '-n', 'sleep', '120') as client, tempfile.TemporaryDirectory() as temp:
        for _ in range(100):
            assert client.poll() is None, 'unable to create separate client netns'
            if os.readlink(f'/proc/{client.pid}/ns/net') != own_net:
                break
            time.sleep(0.01)
        else:
            raise RuntimeError('client did not enter its own network namespace')
        client_ns = ('nsenter', '-t', str(client.pid), '-n', '--')
        run('ip', 'link', 'set', 'lo', 'up')
        for gate, peer in [('g0', 'c0'), ('g1', 'c1')]:
            run('ip', 'link', 'add', gate, 'type', 'veth', 'peer', 'name', peer)
            run('ip', 'link', 'set', peer, 'netns', str(client.pid))
            run('ip', 'link', 'set', gate, 'up')
            run(*client_ns, 'ip', 'link', 'set', peer, 'up')
        for iface, addr in [('g0', f'{IP}/24'), ('g0', '192.168.77.10/24'),
                            ('g0', '10.77.0.1/24'), ('g1', '192.168.78.1/24')]:
            run('ip', 'addr', 'add', addr, 'dev', iface)
        for iface, addr in [('c0', f'{PEER}/24'), ('c0', f'{SECOND}/24'), ('c0', f'{OFF_NET}/24'),
                            ('c1', '192.168.78.2/24'), ('c1', f'{WRONG_DEVICE}/32')]:
            run(*client_ns, 'ip', 'addr', 'add', addr, 'dev', iface)
        run('ip', 'route', 'add', f'{WRONG_DEVICE}/32', 'via', '192.168.78.2', 'dev', 'g1')

        cert, key = (str(Path(temp) / name) for name in ('cert.pem', 'key.pem'))
        run('openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:P-256', '-nodes',
            '-days', '1', '-subj', f'/CN={NAME}', '-addext', f'subjectAltName=DNS:{NAME}',
            '-out', cert, '-keyout', key, stderr=sp.DEVNULL)

        def ask(source=PEER, target=IP, port=PORT, trust=cert, path='/', host=AUTHORITY, sni=NAME):
            p = run(*client_ns, sys.executable, '-B', SCRIPT, '--probe', source, target, str(port),
                    trust, path, host, sni, capture_output=True)
            return json.loads(p.stdout)

        with http.server.HTTPServer(('127.0.0.1', 0), Backend) as upstream:
            upstream.seen = []
            thread = threading.Thread(target=upstream.serve_forever)
            thread.start()
            try:
                def argv(iface='g0/24', listen=IP, *peer):
                    return (binary, 'lan', iface, listen, str(PORT), AUTHORITY, '127.0.0.1',
                            str(upstream.server_port), cert, key, *peer)

                def ready(proc):
                    for _ in range(20):
                        assert proc.poll() is None, 'gateway exited before readiness'
                        if ask(trust='') == 'tcp-ok':
                            return
                        time.sleep(0.05)
                    raise RuntimeError('LAN listener not ready')

                for iface, addr in [('missing/24', IP), ('g1/24', IP), ('g0/23', IP), ('g0/24', '192.168.77.50')]:
                    failed = sp.run(argv(iface, addr), timeout=5, capture_output=True)
                    assert failed.returncode == 1 and b'could not listen' in failed.stderr, failed
                failed = sp.run(argv('g0/24', IP, OFF_NET), timeout=5, capture_output=True)
                assert failed.returncode == 2, failed
                print('PASS wrong/missing interface, unassigned address, prefix mismatch and invalid pinned peer fail closed')

                with process(*argv()) as gateway:
                    ready(gateway)
                    assert ask() == [200, 'fixture setup page']
                    assert ask(path='/passkey/status') == [200, '{"setup":true}']
                    assert ask(path='/api/job') == [401, 'unsigned']
                    assert ask(host='other.test') == [421, '']
                    assert ask(sni='other.test') == 'tls-denied'
                    assert ask(source=SECOND) == [200, 'fixture setup page']
                    assert ask(source=OFF_NET, trust='') == 'tcp-ok'
                    assert ask(source=OFF_NET) == 'tls-denied'
                    assert ask(target='192.168.77.10', trust='') == 'tcp-denied'
                    # Send an in-prefix peer via g1. The unbound socket proves the
                    # route works; only the device-bound gateway rejects it.
                    run(*client_ns, 'ip', 'route', 'add', f'{IP}/32', 'via', '192.168.78.1', 'dev', 'c1')
                    try:
                        with socket.create_server((IP, 0)) as control:
                            assert ask(source=WRONG_DEVICE, port=control.getsockname()[1], trust='') == 'tcp-ok'
                            assert ask(source=WRONG_DEVICE, trust='') == 'tcp-denied'
                    finally:
                        run(*client_ns, 'ip', 'route', 'del', f'{IP}/32')
                    assert ask() == [200, 'fixture setup page']
                assert upstream.seen == [(path, AUTHORITY, None) for path in
                                         ['/', '/passkey/status', '/api/job', '/', '/']], upstream.seen
                print('PASS trusted HTTPS setup, upstream unsigned 401, Host/SNI, exact IP, ingress device and subnet')

                upstream.seen.clear()
                with process(*argv('g0/24', IP, PEER)) as gateway:
                    ready(gateway)
                    assert ask() == [200, 'fixture setup page']
                    assert ask(source=SECOND, trust='') == 'tcp-ok'
                    assert ask(source=SECOND) == 'tls-denied'
                    assert ask(path='/api/job') == [401, 'unsigned']
                assert upstream.seen == [('/', AUTHORITY, None), ('/api/job', AUTHORITY, None)]
                print('PASS optional peer pin admits exactly one in-subnet IPv4 source before TLS')

                def local_ready(proc, port):
                    for _ in range(20):
                        assert proc.poll() is None, 'gateway exited before readiness'
                        if probe('127.0.0.1', '127.0.0.1', port, '', '/', AUTHORITY, NAME) == 'tcp-ok':
                            return
                        time.sleep(0.05)
                    raise RuntimeError('local listener not ready')

                with process(binary, '127.0.0.1', str(PORT), AUTHORITY, '127.0.0.1',
                             str(upstream.server_port), cert, key) as gateway:
                    local_ready(gateway, PORT)
                    assert probe('127.0.0.1', '127.0.0.1', PORT, cert, '/', AUTHORITY, NAME) == [200, 'fixture setup page']
                    assert ask(trust='') == 'tcp-denied'
                print('PASS standalone stays loopback-only')

            finally:
                upstream.shutdown()
                thread.join()


if __name__ == '__main__':
    if len(sys.argv) == 2:
        binary = str(Path(sys.argv[1]).resolve(strict=True))
        sp.run(['unshare', '-Urn', sys.executable, '-B', SCRIPT, '--inside', binary], check=True, timeout=60)
    elif sys.argv[1:2] == ['--inside']:
        inside(sys.argv[2])
    elif sys.argv[1:2] == ['--probe']:
        print(json.dumps(probe(*sys.argv[2:])))
    else:
        sys.exit(f'usage: {SCRIPT} /path/to/hemogate')
