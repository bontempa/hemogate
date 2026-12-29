# HemoGate

[![CI](https://github.com/bontempa/hemogate/actions/workflows/ci.yml/badge.svg)](https://github.com/bontempa/hemogate/actions/workflows/ci.yml) · [Releases](https://github.com/bontempa/hemogate/releases) · [Container](https://github.com/bontempa/hemogate/pkgs/container/hemogate-proxy) · [MIT](LICENSE)

Put HTTPS in front of one local HTTP service without opening a public port. HemoGate runs on Linux x86-64 and ARM64 and needs no cloud account.

[Hemo Suite](https://github.com/bontempa/hemo-suite) · [Hemodock](https://github.com/bontempa/hemodock) · [Hemofiles](https://github.com/bontempa/hemofiles) · [HemoGate](https://github.com/bontempa/hemogate) · [Hemoscout](https://github.com/bontempa/hemoscout) · [Hemovane](https://github.com/bontempa/hemovane)

## Try it on loopback

The example uses a disposable certificate, a test hostname and an existing HTTP server at `127.0.0.1:9122`. Run it as a non-root Linux user with Docker access. Replace the upstream port if necessary. The disposable certificate is for this curl example only.

```sh
mkdir -m 700 demo-tls
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 1 \
  -subj /CN=dock.test -addext subjectAltName=DNS:dock.test \
  -keyout demo-tls/key.pem -out demo-tls/cert.pem
docker run --rm --network host --read-only --cap-drop ALL --security-opt no-new-privileges \
  --user "$(id -u):$(id -g)" -v "$PWD/demo-tls:/tls:ro" \
  ghcr.io/bontempa/hemogate-proxy:0.1.1 \
  127.0.0.1 19443 dock.test:19443 127.0.0.1 9122 /tls/cert.pem /tls/key.pem
```

From a second terminal in the same directory:

```sh
curl --noproxy '*' --cacert demo-tls/cert.pem --resolve dock.test:19443:127.0.0.1 https://dock.test:19443/
```

For native installs, download `hemogate-linux-amd64` or `hemogate-linux-arm64` and `SHA256SUMS` from the same release. Verify the checksum before running. Native builds target Ubuntu 24.04 with glibc and OpenSSL 3. Prefer the container if your system libraries differ.

## Scope

Hemo suite HTTPS reverse proxy. Blood handles configuration, routing, header policy and workers. The native transport uses sockets and OpenSSL. One fixed upstream, HTTP/1.1 only; no certificate issuance, gzip, HTTP/2, WebSocket upgrades or chunked request bodies. One request per connection. Request headers are capped at 32 KiB. Bodies are bounded in memory; responses stream. No administrative web endpoint.

## Local build

Use the Blood toolchain in `package.blood`, a C compiler, OpenSSL headers, Linux glibc, Docker, Bash and binutils. Use a private `TMPDIR`. Build and test with `./verify.sh` (Python 3, curl, Node, `NODE_PATH` with playwright-core, `CHROMIUM` executable). This creates `hemogate:local` from the local executable and its libraries. Rebuild after OS library updates. Test certificates are ephemeral and not in the image.

To include the optional standalone pairing, pass the path to a public Hemodock Linux executable: `./verify.sh /path/to/hemodock`. The fixture uses token-file mode and a nonexistent Docker socket. It checks the dashboard, public health endpoint, and rejection of an unauthenticated job request through HTTPS. It does not test suite passkeys.

## Standalone

`hemogate 127.0.0.1 19443 dock.test:19443 127.0.0.1 9122 CERT_PEM KEY_PEM` uses loopback for both ends. Supply a matching SNI name and Host including port. Body limit 8 MiB. On Linux use host networking for a host loopback upstream. Mount certificates read-only with access for the unprivileged user, drop capabilities and set a read-only filesystem; see `smoke.py`. Do not mount the Docker socket. The example is not a LAN listener.

`hemogate dashboard dock.test:19443 127.0.0.1:9122` prints a standalone, read-only HTML preview of the arguments, not a live monitor. The theme, layout and controls use the checked-in hemo-core `--page` snapshot.

## Opt-in LAN listener (Linux)

`hemogate lan IFACE/PREFIX LISTEN_IP PORT AUTHORITY UPSTREAM_IP UPSTREAM_PORT CERT_PEM KEY_PEM [PEER_IP]`

`IFACE/PREFIX` is an interface name and its IPv4 prefix length, e.g. `eth0/24`. `LISTEN_IP` must be an RFC1918 IPv4 address assigned with that exact prefix on the named, up, non-loopback interface. Linux must allow `SO_BINDTODEVICE`; the gateway does not fall back to an unrestricted socket. The upstream must be a literal loopback IPv4 address. A peer must arrive on the bound interface and have a source address within the configured subnet; if `PEER_IP` is supplied, only that single in-subnet IPv4 source is accepted (use this for initial enrollment). This is network filtering, not client identity or a replacement for upstream management authorization.

Use a matching DNS name for SNI and the configured DNS authority for HTTP Host (a bare name for default HTTPS, include the port for non-default HTTPS). Clients must trust the supplied certificate chain. LAN mode forwards requests with the standalone header policy and does not sign them or grant management privileges. The upstream must enforce its own authorization even on loopback. Run `python3 -B tests/lan.py /path/to/hemogate` for the disposable network-namespace fixture (`ip`, `unshare`, `nsenter`, OpenSSL, and unprivileged user namespaces required).
