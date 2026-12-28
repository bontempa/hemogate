#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <ifaddrs.h>
#include <limits.h>
#include <net/if.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
#include <openssl/err.h>
#include <openssl/ssl.h>

// Transport only: opaque OpenSSL handles, socket I/O, and monotonic deadlines.
uint64_t hg_now(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t) != 0) return 0;
    return (uint64_t)t.tv_sec * 1000 + (uint64_t)t.tv_nsec / 1000000;
}

static int ready(int fd, short events, uint64_t deadline) {
    struct pollfd p = { .fd = fd, .events = events };
    for (;;) {
        uint64_t now = hg_now();
        if (now >= deadline) return 0;
        uint64_t left = deadline - now;
        int r = poll(&p, 1, left > INT_MAX ? INT_MAX : (int)left);
        if (r >= 0) return r;
        if (errno != EINTR) return -1;
    }
}

static int sni(SSL *ssl, int *alert, void *arg) {
    const char *got = SSL_get_servername(ssl, TLSEXT_NAMETYPE_host_name);
    const unsigned char *want = arg;
    if (got != NULL) {
        const unsigned char *p = (const unsigned char *)got;
        size_t i = 0;
        while (p[i] && want[i]) {
            unsigned char ch = p[i];
            if (ch >= 'A' && ch <= 'Z') ch += 'a' - 'A';
            if (ch != want[i]) break;
            ++i;
        }
        if (!p[i] && !want[i]) return SSL_TLSEXT_ERR_OK;
    }
    *alert = SSL_AD_UNRECOGNIZED_NAME;
    return SSL_TLSEXT_ERR_ALERT_FATAL;
}

static int cstr(char *out, size_t cap, const uint8_t *p, size_t n) {
    if (!n || n >= cap || memchr(p, 0, n)) return 0;
    memcpy(out, p, n);
    out[n] = 0;
    return 1;
}

static int no_password(char *buf, int n, int rwflag, void *userdata) {
    (void)buf; (void)n; (void)rwflag; (void)userdata;
    return 0;
}

struct tls_context { SSL_CTX *ctx; char name[254]; };

uint64_t hg_tls_context(const uint8_t *name, size_t name_len,
                        const uint8_t *cert, size_t cert_len,
                        const uint8_t *key, size_t key_len) {
    char cert_path[PATH_MAX], key_path[PATH_MAX];
    if (!cstr(cert_path, sizeof cert_path, cert, cert_len) ||
        !cstr(key_path, sizeof key_path, key, key_len)) return 0;
    // OpenSSL's socket BIO may write to a closed peer. Do not log/dump secrets.
    if (signal(SIGPIPE, SIG_IGN) == SIG_ERR || prctl(PR_SET_DUMPABLE, 0) != 0) return 0;
    struct tls_context *t = OPENSSL_zalloc(sizeof *t);
    if (!t) return 0;
    if (!cstr(t->name, sizeof t->name, name, name_len)) goto fail;
    t->ctx = SSL_CTX_new(TLS_server_method());
    if (!t->ctx || SSL_CTX_set_min_proto_version(t->ctx, TLS1_2_VERSION) != 1) goto fail;
    SSL_CTX_set_options(t->ctx, SSL_OP_NO_RENEGOTIATION | SSL_OP_NO_COMPRESSION | SSL_OP_NO_TICKET);
    if (SSL_CTX_set_cipher_list(t->ctx,
        "ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:"
        "ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384:"
        "ECDHE-ECDSA-CHACHA20-POLY1305:ECDHE-RSA-CHACHA20-POLY1305") != 1) goto fail;
    SSL_CTX_set_session_cache_mode(t->ctx, SSL_SESS_CACHE_OFF);
    if (SSL_CTX_set_num_tickets(t->ctx, 0) != 1) goto fail;
    SSL_CTX_set_default_passwd_cb(t->ctx, no_password);
    if (SSL_CTX_use_certificate_chain_file(t->ctx, cert_path) != 1 ||
        SSL_CTX_use_PrivateKey_file(t->ctx, key_path, SSL_FILETYPE_PEM) != 1 ||
        SSL_CTX_check_private_key(t->ctx) != 1) goto fail;
    SSL_CTX_set_tlsext_servername_callback(t->ctx, sni);
    SSL_CTX_set_tlsext_servername_arg(t->ctx, t->name);
    return (uintptr_t)t;
fail:
    SSL_CTX_free(t->ctx);
    OPENSSL_free(t);
    return 0;
}

void hg_tls_context_free(uint64_t handle) {
    struct tls_context *t = (void *)(uintptr_t)handle;
    SSL_CTX_free(t->ctx);
    OPENSSL_free(t);
}

static struct sockaddr_in address(uint32_t ip, uint16_t port) {
    return (struct sockaddr_in){ .sin_family = AF_INET, .sin_port = htons(port),
                                .sin_addr = { .s_addr = htonl(ip) } };
}

static int listen_at(int fd, const struct sockaddr *a, socklen_t n, int backlog) {
    int one = 1;
    if (setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof one) == 0 &&
        bind(fd, a, n) == 0 && listen(fd, backlog) == 0) return fd;
    close(fd);
    return -1;
}

int32_t hg_listen(uint32_t ip, uint16_t port, int32_t backlog) {
    if ((ip >> 24) != 127 || !port) return -1;
    int fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return -1;
    struct sockaddr_in a = address(ip, port);
    return listen_at(fd, (struct sockaddr *)&a, sizeof a, backlog);
}

static int interface_address(const char *iface, uint32_t ip, uint32_t mask) {
    struct ifaddrs *addresses;
    if (getifaddrs(&addresses) != 0) return 0;
    int found = 0;
    for (struct ifaddrs *a = addresses; a; a = a->ifa_next) {
        if (strcmp(a->ifa_name, iface) != 0 || !(a->ifa_flags & IFF_UP) ||
            (a->ifa_flags & IFF_LOOPBACK) || !a->ifa_addr || !a->ifa_netmask ||
            a->ifa_addr->sa_family != AF_INET || a->ifa_netmask->sa_family != AF_INET) continue;
        const struct sockaddr_in *addr = (const struct sockaddr_in *)a->ifa_addr;
        const struct sockaddr_in *netmask = (const struct sockaddr_in *)a->ifa_netmask;
        if (addr->sin_addr.s_addr == htonl(ip) && netmask->sin_addr.s_addr == htonl(mask)) {
            found = 1;
            break;
        }
    }
    freeifaddrs(addresses);
    return found;
}

int32_t hg_listen_lan(const uint8_t *name, size_t n, uint32_t ip, uint8_t prefix,
                      uint16_t port, int32_t backlog) {
    char iface[IFNAMSIZ];
    if (!ip || !port || !prefix || prefix > 32 || !cstr(iface, sizeof iface, name, n)) return -1;
    int fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
    if (fd < 0) return -1;
    if (setsockopt(fd, SOL_SOCKET, SO_BINDTODEVICE, iface, n + 1) != 0 ||
        !interface_address(iface, ip, UINT32_MAX << (32 - prefix))) {
        close(fd);
        return -1;
    }
    struct sockaddr_in a = address(ip, port);
    return listen_at(fd, (struct sockaddr *)&a, sizeof a, backlog);
}

int32_t hg_accept(int32_t fd) {
    for (;;) {
        int peer = accept4(fd, NULL, NULL, SOCK_NONBLOCK | SOCK_CLOEXEC);
        if (peer >= 0) return peer;
        if (errno != EINTR && errno != ECONNABORTED && errno != EPROTO) return -1;
    }
}

int32_t hg_accept_lan(int32_t fd, uint32_t ip, uint8_t prefix, uint32_t allowed_peer) {
    if (!prefix || prefix > 32) return -1;
    const uint32_t mask = UINT32_MAX << (32 - prefix);
    for (;;) {
        struct sockaddr_in addr;
        socklen_t len = sizeof addr;
        int peer = accept4(fd, (struct sockaddr *)&addr, &len, SOCK_NONBLOCK | SOCK_CLOEXEC);
        if (peer >= 0) {
            if (len == sizeof addr && addr.sin_family == AF_INET) {
                uint32_t source = ntohl(addr.sin_addr.s_addr);
                if ((source & mask) == (ip & mask) && (!allowed_peer || source == allowed_peer)) return peer;
            }
            close(peer);
            continue;
        }
        if (errno != EINTR && errno != ECONNABORTED && errno != EPROTO) return -1;
    }
}

int32_t hg_connect(uint32_t ip, uint16_t port, uint64_t deadline) {
    int fd = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0) return -1;
    struct sockaddr_in a = address(ip, port);
    if (connect(fd, (struct sockaddr *)&a, sizeof a) == 0) return fd;
    if (errno == EINPROGRESS && ready(fd, POLLOUT, deadline) > 0) {
        int err;
        socklen_t n = sizeof err;
        if (getsockopt(fd, SOL_SOCKET, SO_ERROR, &err, &n) == 0 && !err) return fd;
    }
    close(fd);
    return -1;
}

void hg_close(int32_t fd) { close(fd); }
void hg_stop(int32_t fd) { shutdown(fd, SHUT_RDWR); }

// On I/O: positive byte count; 0 EOF; -1 error; -2 deadline.
static int tls_wait(SSL *ssl, int result, uint64_t deadline) {
    int err = SSL_get_error(ssl, result);
    if (err == SSL_ERROR_ZERO_RETURN) return 0;
    if (err != SSL_ERROR_WANT_READ && err != SSL_ERROR_WANT_WRITE) return -1;
    int r = ready(SSL_get_fd(ssl), err == SSL_ERROR_WANT_READ ? POLLIN : POLLOUT, deadline);
    return r == 0 ? -2 : r;
}

uint64_t hg_handshake(uint64_t handle, int32_t fd, uint64_t deadline) {
    struct tls_context *t = (void *)(uintptr_t)handle;
    SSL *ssl = SSL_new(t->ctx);
    if (!ssl) return 0;
    if (SSL_set_fd(ssl, fd) == 1) {
        while (hg_now() < deadline) {
            ERR_clear_error();
            int rc = SSL_accept(ssl);
            if (rc == 1) return (uintptr_t)ssl;
            if (tls_wait(ssl, rc, deadline) <= 0) break;
        }
    }
    SSL_free(ssl);
    return 0;
}

void hg_tls_free(uint64_t handle, uint64_t deadline) {
    SSL *ssl = (void *)(uintptr_t)handle;
    // Send close_notify if possible; do not wait for the peer's reply.
    while (hg_now() < deadline) {
        ERR_clear_error();
        int rc = SSL_shutdown(ssl);
        if (rc >= 0 || tls_wait(ssl, rc, deadline) <= 0) break;
    }
    SSL_free(ssl);
}

int32_t hg_tls_read(uint64_t handle, uint8_t *data, size_t n, uint64_t deadline) {
    SSL *ssl = (void *)(uintptr_t)handle;
    while (hg_now() < deadline) {
        ERR_clear_error();
        int rc = SSL_read(ssl, data, n > INT_MAX ? INT_MAX : (int)n);
        if (rc > 0) return rc;
        rc = tls_wait(ssl, rc, deadline);
        if (rc <= 0) return rc;
    }
    return -2;
}

int32_t hg_tls_write(uint64_t handle, const uint8_t *data, size_t n, uint64_t deadline) {
    SSL *ssl = (void *)(uintptr_t)handle;
    while (hg_now() < deadline) {
        ERR_clear_error();
        int rc = SSL_write(ssl, data, n > INT_MAX ? INT_MAX : (int)n);
        if (rc > 0) return rc;
        rc = tls_wait(ssl, rc, deadline);
        if (rc <= 0) return rc;
    }
    return -2;
}

int32_t hg_recv(int32_t fd, uint8_t *data, size_t n, uint64_t deadline) {
    for (;;) {
        int r = ready(fd, POLLIN, deadline);
        if (r <= 0) return r == 0 ? -2 : -1;
        ssize_t m = recv(fd, data, n, 0);
        if (m >= 0) return (int32_t)m;
        if (errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK) return -1;
    }
}

int32_t hg_send(int32_t fd, const uint8_t *data, size_t n, uint64_t deadline) {
    for (;;) {
        int r = ready(fd, POLLOUT, deadline);
        if (r <= 0) return r == 0 ? -2 : -1;
        ssize_t m = send(fd, data, n, MSG_NOSIGNAL);
        if (m >= 0) return (int32_t)m;
        if (errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK) return -1;
    }
}
