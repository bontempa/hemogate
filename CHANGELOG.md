# Changelog

## 0.1.2

HemoGate puts HTTPS in front of one local HTTP service.

- Refresh the offline route preview with the shared Hemo browser policy, including batched search matching.

The native Linux executables require glibc and OpenSSL 3 as supplied by Ubuntu 24.04. The multi-platform container includes its runtime libraries: `ghcr.io/bontempa/hemogate-proxy:0.1.2`. Supply your own TLS certificate and private key. No ACME, HTTP/2 or WebSocket support.

## 0.1.1

HemoGate puts HTTPS in front of one local HTTP service.

- Serve over loopback or one explicit Linux LAN interface. Optionally restrict enrollment to a single peer IP.
- Check SNI and HTTP Host, cap request sizes, and stream upstream responses.
- Render an offline route preview with the shared Hemo interface.

The native Linux executables require glibc and OpenSSL 3 as supplied by Ubuntu 24.04. The multi-platform container includes its runtime libraries: `ghcr.io/bontempa/hemogate-proxy:0.1.1`. Supply your own TLS certificate and private key. No ACME, HTTP/2 or WebSocket support.
