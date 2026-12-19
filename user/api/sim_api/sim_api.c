#define _POSIX_C_SOURCE 200809L
#include "sim_api.h"

#include <errno.h>
#include <math.h>
#include <netdb.h>
#include <netinet/tcp.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/types.h>
#include <sys/un.h>
#include <unistd.h>

#define SIM_PROTO_VERSION 2u
#define SIM_MAX_PAYLOAD (4u * 1024u * 1024u)
#define SIM_HEADER_SIZE 8u
#define SIM_FB_HEADER_SIZE 24u

#define SIM_TYPE_HELLO 0x00u
#define SIM_TYPE_SET_SERVO 0x01u
#define SIM_TYPE_SET_MOTORSPEED 0x02u
#define SIM_TYPE_GET_FB 0x10u
#define SIM_TYPE_GET_IMU 0x11u
#define SIM_TYPE_CAM_INIT 0x12u
#define SIM_TYPE_PUT_PROC 0x13u
#define SIM_TYPE_FB 0x81u
#define SIM_TYPE_IMU 0x82u
#define SIM_TYPE_ERROR 0x8Fu
#define SIM_TYPE_CAM_INIT_OK 0x92u

typedef struct sim_conn {
    int transport; /* 0 = Unix socket, 1 = TCP */
    char socket_path[256];
    char host[256];
    uint16_t port;
    char session[65];
    int32_t timeout_s;
    int fd;
    int broken;
    int refcount;
    uint32_t next_proc_seq;
    int cam_inited;
    uint16_t cam_width;
    uint16_t cam_height;
    uint8_t cam_mode;
    uint8_t cam_quality;
    uint16_t cam_fps;
    pthread_mutex_t lock;
    struct sim_conn* next;
} sim_conn_t;

struct sim_api_ctx {
    sim_conn_t* conn;
};

static pthread_mutex_t g_registry_lock = PTHREAD_MUTEX_INITIALIZER;
static sim_conn_t* g_conns = NULL;

static uint16_t rd_u16le(const uint8_t* p) {
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static uint32_t rd_u32le(const uint8_t* p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static uint64_t rd_u64le(const uint8_t* p) {
    return (uint64_t)rd_u32le(p) | ((uint64_t)rd_u32le(p + 4) << 32);
}

static void wr_u16le(uint8_t* p, uint16_t v) {
    p[0] = (uint8_t)(v & 0xffu);
    p[1] = (uint8_t)((v >> 8) & 0xffu);
}

static void wr_u32le(uint8_t* p, uint32_t v) {
    p[0] = (uint8_t)(v & 0xffu);
    p[1] = (uint8_t)((v >> 8) & 0xffu);
    p[2] = (uint8_t)((v >> 16) & 0xffu);
    p[3] = (uint8_t)((v >> 24) & 0xffu);
}

static void wr_u64le(uint8_t* p, uint64_t v) {
    wr_u32le(p, (uint32_t)(v & 0xffffffffu));
    wr_u32le(p + 4, (uint32_t)(v >> 32));
}

static float rd_f32le(const uint8_t* p) {
    uint32_t v = rd_u32le(p);
    float f;
    memcpy(&f, &v, sizeof(f));
    return f;
}

static void wr_f32le(uint8_t* p, float f) {
    uint32_t v;
    memcpy(&v, &f, sizeof(v));
    wr_u32le(p, v);
}

static int is_transport_error(int32_t rc) {
    return rc == SIM_API_ERR_TIMEOUT || rc == SIM_API_ERR_IO ||
           rc == SIM_API_ERR_CONNECT || rc == SIM_API_ERR_BROKEN ||
           rc == SIM_API_ERR_NOT_CONNECTED;
}

static int32_t send_all(int fd, const uint8_t* buf, size_t len) {
    size_t off = 0;
    int flags = 0;
#ifdef MSG_NOSIGNAL
    flags = MSG_NOSIGNAL;
#endif
    while (off < len) {
        ssize_t n = send(fd, buf + off, len - off, flags);
        if (n < 0) {
            if (errno == EINTR) continue;
            if (errno == EAGAIN || errno == EWOULDBLOCK) return SIM_API_ERR_TIMEOUT;
            return SIM_API_ERR_IO;
        }
        if (n == 0) return SIM_API_ERR_IO;
        off += (size_t)n;
    }
    return SIM_API_OK;
}

static int32_t recv_all(int fd, uint8_t* buf, size_t len) {
    size_t off = 0;
    while (off < len) {
        ssize_t n = recv(fd, buf + off, len - off, 0);
        if (n < 0) {
            if (errno == EINTR) continue;
            if (errno == EAGAIN || errno == EWOULDBLOCK) return SIM_API_ERR_TIMEOUT;
            return SIM_API_ERR_IO;
        }
        if (n == 0) return SIM_API_ERR_IO;
        off += (size_t)n;
    }
    return SIM_API_OK;
}

static int32_t send_frame(int fd, uint8_t type, const uint8_t* payload, uint32_t len) {
    if (len > SIM_MAX_PAYLOAD) return SIM_API_ERR_BAD_LEN;
    uint8_t hdr[SIM_HEADER_SIZE];
    hdr[0] = type;
    hdr[1] = 0;
    hdr[2] = 0;
    hdr[3] = 0;
    wr_u32le(hdr + 4, len);
    int32_t rc = send_all(fd, hdr, sizeof(hdr));
    if (rc != SIM_API_OK) return rc;
    if (len > 0) {
        rc = send_all(fd, payload, len);
        if (rc != SIM_API_OK) return rc;
    }
    return SIM_API_OK;
}

static int32_t read_frame(int fd, uint8_t* type, uint8_t** payload, uint32_t* len) {
    uint8_t hdr[SIM_HEADER_SIZE];
    int32_t rc = recv_all(fd, hdr, sizeof(hdr));
    if (rc != SIM_API_OK) return rc;
    *type = hdr[0];
    uint32_t n = rd_u32le(hdr + 4);
    if (n > SIM_MAX_PAYLOAD) return SIM_API_ERR_BAD_LEN;
    if (n == 0) {
        *payload = NULL;
        *len = 0;
        return SIM_API_OK;
    }
    uint8_t* data = (uint8_t*)malloc(n);
    if (!data) return SIM_API_ERR_NO_MEMORY;
    rc = recv_all(fd, data, n);
    if (rc != SIM_API_OK) {
        free(data);
        return rc;
    }
    *payload = data;
    *len = n;
    return SIM_API_OK;
}

static int32_t map_error_payload(const uint8_t* payload, uint32_t len) {
    char text[32];
    uint32_t n = len < sizeof(text) - 1 ? len : (uint32_t)(sizeof(text) - 1);
    uint32_t k = 0;
    for (uint32_t i = 0; i < n; ++i) {
        if (payload[i] == 0 || payload[i] == ' ') break;
        text[k++] = (char)payload[i];
    }
    text[k] = 0;
    if (strcmp(text, "BAD_TOKEN") == 0) return SIM_API_ERR_BAD_TOKEN;
    if (strcmp(text, "BAD_SESSION") == 0) return SIM_API_ERR_BAD_TOKEN;
    if (strcmp(text, "BAD_VERSION") == 0) return SIM_API_ERR_BAD_VERSION;
    if (strcmp(text, "NOT_READY") == 0) return SIM_API_ERR_NOT_READY;
    if (strcmp(text, "BUSY") == 0) return SIM_API_ERR_BUSY;
    if (strcmp(text, "NO_FRAME") == 0) return SIM_API_ERR_NO_FRAME;
    if (strcmp(text, "BAD_LEN") == 0) return SIM_API_ERR_BAD_LEN;
    if (strcmp(text, "BAD_STATE") == 0) return SIM_API_ERR_BAD_STATE;
    if (strcmp(text, "UNKNOWN_TYPE") == 0) return SIM_API_ERR_UNKNOWN_TYPE;
    if (strcmp(text, "BAD_CONFIG") == 0) return SIM_API_ERR_BAD_CONFIG;
    if (strcmp(text, "BAD_IMAGE") == 0) return SIM_API_ERR_BAD_IMAGE;
    return SIM_API_ERR_BAD_STATE;
}

static void set_socket_options(int fd, int32_t timeout_s) {
    if (timeout_s <= 0) timeout_s = 2;
    if (timeout_s > 60) timeout_s = 60;
    struct timeval tv;
    tv.tv_sec = timeout_s;
    tv.tv_usec = 0;
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
}

static int connect_unix(const char* socket_path) {
    if (!socket_path || !*socket_path) return -1;
    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    if (strlen(socket_path) >= sizeof(addr.sun_path)) return -1;
    strcpy(addr.sun_path, socket_path);
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) return -1;
    if (connect(fd, (struct sockaddr*)&addr, sizeof(addr)) != 0) {
        close(fd);
        return -1;
    }
    return fd;
}

/* Parse tcp://host[:port], host:port, or [IPv6]:port. */
static int parse_tcp_endpoint(const char* spec, char* host, size_t host_cap,
                              uint16_t* port) {
    if (!spec || !*spec) return -1;
    const char* p = spec;
    if (strncmp(p, "tcp://", 6) == 0) {
        p += 6;
    } else if (p[0] == '/') {
        return -1;
    }
    if (!*p) return -1;
    const char* host_start = p;
    size_t host_len = 0;
    const char* colon = NULL;
    if (*p == '[') {
        const char* rb = strchr(p, ']');
        if (!rb) return -1;
        host_start = p + 1;
        host_len = (size_t)(rb - host_start);
        if (rb[1] == ':') colon = rb + 1;
        else if (rb[1] != '\0') return -1;
    } else {
        colon = strrchr(p, ':');
        host_len = colon ? (size_t)(colon - p) : strlen(p);
    }
    if (host_len == 0 || host_len >= host_cap) return -1;
    memcpy(host, host_start, host_len);
    host[host_len] = '\0';
    unsigned long pnum = 31000ul;
    if (colon) {
        const char* portstr = colon + 1;
        if (!*portstr) return -1;
        char* end = NULL;
        errno = 0;
        pnum = strtoul(portstr, &end, 10);
        if (errno != 0 || !end || *end != '\0' || pnum == 0 || pnum > 65535ul) {
            return -1;
        }
    }
    *port = (uint16_t)pnum;
    return 0;
}

static int connect_tcp(const char* host, uint16_t port) {
    char portstr[16];
    snprintf(portstr, sizeof(portstr), "%u", (unsigned)port);
    struct addrinfo hints;
    memset(&hints, 0, sizeof(hints));
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    struct addrinfo* res = NULL;
    if (getaddrinfo(host, portstr, &hints, &res) != 0 || !res) return -1;
    int fd = -1;
    for (struct addrinfo* ai = res; ai; ai = ai->ai_next) {
        fd = socket(ai->ai_family, ai->ai_socktype, ai->ai_protocol);
        if (fd < 0) continue;
        if (connect(fd, ai->ai_addr, ai->ai_addrlen) == 0) break;
        close(fd);
        fd = -1;
    }
    freeaddrinfo(res);
    return fd;
}

static int32_t connect_new_conn(sim_conn_t* conn) {
    int fd = conn->transport == 1
        ? connect_tcp(conn->host, conn->port)
        : connect_unix(conn->socket_path);
    if (fd < 0) return SIM_API_ERR_CONNECT;
    set_socket_options(fd, conn->timeout_s);
    if (conn->transport == 1) {
        int one = 1;
        setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
        setsockopt(fd, SOL_SOCKET, SO_KEEPALIVE, &one, sizeof(one));
    }
    conn->fd = fd;
    conn->broken = 0;
    size_t sess_len = strlen(conn->session);
    if (sess_len > 64) sess_len = 64;
    uint8_t hello[2 + 64];
    hello[0] = (uint8_t)SIM_PROTO_VERSION;
    hello[1] = (uint8_t)sess_len;
    if (sess_len) memcpy(hello + 2, conn->session, sess_len);
    int32_t rc = send_frame(fd, SIM_TYPE_HELLO, hello, (uint32_t)(2u + sess_len));
    if (rc != SIM_API_OK) goto fail;
    uint8_t type = 0;
    uint8_t* payload = NULL;
    uint32_t plen = 0;
    rc = read_frame(fd, &type, &payload, &plen);
    if (rc != SIM_API_OK) goto fail;
    if (type == SIM_TYPE_ERROR) {
        rc = map_error_payload(payload, plen);
        free(payload);
        goto fail;
    }
    if (type != SIM_TYPE_HELLO || plen != 0) {
        free(payload);
        rc = SIM_API_ERR_BAD_STATE;
        goto fail;
    }
    free(payload);
    return SIM_API_OK;
fail:
    close(fd);
    conn->fd = -1;
    conn->broken = 1;
    return rc;
}

int32_t sim_api_open(const char* socket_path, const char* session,
                     int32_t timeout_s, sim_api_ctx_t** out_ctx) {
    if (!out_ctx) return SIM_API_ERR_NULL_PTR;
    *out_ctx = NULL;
    int transport = 0;
    char unix_path[256] = {0};
    char host[256] = {0};
    uint16_t port = 0;
    const char* target = socket_path;
    const char* env_sock = getenv("FOGSIM_API_SOCK");
    if ((!target || !*target) && env_sock && *env_sock) target = env_sock;
    if (target && *target) {
        if (strncmp(target, "tcp://", 6) == 0 ||
            (target[0] != '/' && strchr(target, ':') != NULL)) {
            if (parse_tcp_endpoint(target, host, sizeof(host), &port) != 0) {
                return SIM_API_ERR_INVALID_PARAM;
            }
            transport = 1;
        } else {
            size_t len = strlen(target);
            if (len == 0 || len >= sizeof(unix_path)) {
                return SIM_API_ERR_INVALID_PARAM;
            }
            memcpy(unix_path, target, len + 1);
        }
    } else {
        const char* env_host = getenv("FOGSIM_API_HOST");
        const char* env_port = getenv("FOGSIM_API_PORT");
        if (env_host && *env_host) {
            size_t hlen = strlen(env_host);
            if (hlen >= sizeof(host)) return SIM_API_ERR_INVALID_PARAM;
            memcpy(host, env_host, hlen + 1);
            unsigned long pnum = 31000ul;
            if (env_port && *env_port) {
                char* end = NULL;
                errno = 0;
                pnum = strtoul(env_port, &end, 10);
                if (errno != 0 || !end || *end != '\0' ||
                    pnum == 0 || pnum > 65535ul) {
                    return SIM_API_ERR_INVALID_PARAM;
                }
            }
            port = (uint16_t)pnum;
            transport = 1;
        } else {
            return SIM_API_ERR_INVALID_PARAM;
        }
    }
    if (!session || !*session) session = getenv("FOGSIM_SESSION");
    if (!session || !*session) session = getenv("FOGSIM_API_TOKEN");
    if (!session) session = "";
    size_t sess_len = strlen(session);
    if (sess_len > 64) return SIM_API_ERR_BAD_TOKEN;
    if (transport == 1 && sess_len == 0) return SIM_API_ERR_BAD_TOKEN;
    if (timeout_s <= 0) timeout_s = 2;
    if (timeout_s > 60) timeout_s = 60;

    pthread_mutex_lock(&g_registry_lock);
    sim_conn_t* conn = g_conns;
    while (conn) {
        int same = conn->transport == transport &&
                   strcmp(conn->session, session) == 0;
        if (same) {
            same = transport == 1
                ? (conn->port == port && strcmp(conn->host, host) == 0)
                : (strcmp(conn->socket_path, unix_path) == 0);
        }
        if (same) {
            conn->refcount++;
            pthread_mutex_unlock(&g_registry_lock);
            sim_api_ctx_t* ctx = (sim_api_ctx_t*)calloc(1, sizeof(*ctx));
            if (!ctx) {
                pthread_mutex_lock(&g_registry_lock);
                conn->refcount--;
                pthread_mutex_unlock(&g_registry_lock);
                return SIM_API_ERR_NO_MEMORY;
            }
            ctx->conn = conn;
            *out_ctx = ctx;
            return SIM_API_OK;
        }
        conn = conn->next;
    }

    conn = (sim_conn_t*)calloc(1, sizeof(*conn));
    if (!conn) {
        pthread_mutex_unlock(&g_registry_lock);
        return SIM_API_ERR_NO_MEMORY;
    }
    conn->transport = transport;
    if (transport == 1) {
        memcpy(conn->host, host, strlen(host) + 1);
        conn->port = port;
    } else {
        memcpy(conn->socket_path, unix_path, strlen(unix_path) + 1);
    }
    memcpy(conn->session, session, sess_len + 1);
    conn->timeout_s = timeout_s;
    conn->fd = -1;
    conn->refcount = 1;
    pthread_mutex_init(&conn->lock, NULL);
    int32_t rc = connect_new_conn(conn);
    if (rc != SIM_API_OK) {
        pthread_mutex_destroy(&conn->lock);
        free(conn);
        pthread_mutex_unlock(&g_registry_lock);
        return rc;
    }
    conn->next = g_conns;
    g_conns = conn;
    pthread_mutex_unlock(&g_registry_lock);

    sim_api_ctx_t* ctx = (sim_api_ctx_t*)calloc(1, sizeof(*ctx));
    if (!ctx) {
        pthread_mutex_lock(&g_registry_lock);
        sim_conn_t** pp = &g_conns;
        while (*pp && *pp != conn) pp = &(*pp)->next;
        if (*pp == conn) *pp = conn->next;
        conn->refcount = 0;
        pthread_mutex_lock(&conn->lock);
        if (conn->fd >= 0) close(conn->fd);
        conn->fd = -1;
        pthread_mutex_unlock(&conn->lock);
        pthread_mutex_destroy(&conn->lock);
        free(conn);
        pthread_mutex_unlock(&g_registry_lock);
        return SIM_API_ERR_NO_MEMORY;
    }
    ctx->conn = conn;
    *out_ctx = ctx;
    return SIM_API_OK;
}

int32_t sim_api_close(sim_api_ctx_t* ctx) {
    if (!ctx) return SIM_API_ERR_NULL_PTR;
    pthread_mutex_lock(&g_registry_lock);
    sim_conn_t* conn = ctx->conn;
    if (conn) {
        conn->refcount--;
        if (conn->refcount <= 0) {
            sim_conn_t** pp = &g_conns;
            while (*pp && *pp != conn) pp = &(*pp)->next;
            if (*pp == conn) *pp = conn->next;
            pthread_mutex_lock(&conn->lock);
            if (conn->fd >= 0) close(conn->fd);
            conn->fd = -1;
            pthread_mutex_unlock(&conn->lock);
            pthread_mutex_destroy(&conn->lock);
            free(conn);
        }
    }
    pthread_mutex_unlock(&g_registry_lock);
    free(ctx);
    return SIM_API_OK;
}

static int32_t cam_init_locked(sim_conn_t* conn, uint16_t width, uint16_t height,
                               uint8_t mode, uint8_t quality, uint16_t fps,
                               sim_api_cam_config_t* out_cfg) {
    if (!conn || conn->broken) return SIM_API_ERR_BROKEN;
    if (width == 0 || height == 0 || quality == 0) return SIM_API_ERR_INVALID_PARAM;
    if (mode != 0 && mode != 1) return SIM_API_ERR_INVALID_PARAM;
    if (fps > 100) return SIM_API_ERR_INVALID_PARAM;
    uint8_t payload[8];
    wr_u16le(payload + 0, width);
    wr_u16le(payload + 2, height);
    payload[4] = mode;
    payload[5] = quality;
    wr_u16le(payload + 6, fps);
    int32_t rc = send_frame(conn->fd, SIM_TYPE_CAM_INIT, payload, sizeof(payload));
    if (rc != SIM_API_OK) return rc;
    for (int attempt = 0; attempt < 4; ++attempt) {
        uint8_t type = 0;
        uint8_t* resp = NULL;
        uint32_t plen = 0;
        rc = read_frame(conn->fd, &type, &resp, &plen);
        if (rc != SIM_API_OK) return rc;
        if (type == SIM_TYPE_ERROR) {
            rc = map_error_payload(resp, plen);
            free(resp);
            return rc;
        }
        if (type == SIM_TYPE_CAM_INIT_OK && plen == 8) {
            uint16_t ow = rd_u16le(resp + 0);
            uint16_t oh = rd_u16le(resp + 2);
            uint8_t om = resp[4];
            uint8_t oq = resp[5];
            uint16_t of = rd_u16le(resp + 6);
            free(resp);
            conn->cam_inited = 1;
            conn->cam_width = ow;
            conn->cam_height = oh;
            conn->cam_mode = om;
            conn->cam_quality = oq;
            conn->cam_fps = of;
            if (out_cfg) {
                out_cfg->width = ow;
                out_cfg->height = oh;
                out_cfg->mode = om;
                out_cfg->quality = oq;
                out_cfg->fps = of;
            }
            return SIM_API_OK;
        }
        free(resp);
        if (type != SIM_TYPE_FB && type != SIM_TYPE_IMU) return SIM_API_ERR_BAD_STATE;
    }
    return SIM_API_ERR_BAD_STATE;
}

int32_t sim_api_cam_init(sim_api_ctx_t* ctx, uint16_t width, uint16_t height,
                         uint8_t mode, uint8_t quality, uint16_t fps,
                         sim_api_cam_config_t* out_cfg) {
    if (!ctx || !ctx->conn) return SIM_API_ERR_NULL_PTR;
    sim_conn_t* conn = ctx->conn;
    pthread_mutex_lock(&conn->lock);
    int32_t rc = cam_init_locked(conn, width, height, mode, quality, fps, out_cfg);
    if (is_transport_error(rc)) conn->broken = 1;
    pthread_mutex_unlock(&conn->lock);
    return rc;
}

int32_t sim_api_get_fb(sim_api_ctx_t* ctx, int32_t use_cam_cfg,
                       uint16_t width, uint16_t height, uint8_t mode, uint8_t quality,
                       uint8_t* buf, uint32_t cap,
                       sim_api_fb_meta_t* meta, uint32_t* out_len) {
    if (!ctx || !ctx->conn) return SIM_API_ERR_NULL_PTR;
    if (!meta || !out_len) return SIM_API_ERR_NULL_PTR;
    if (!buf && cap > 0) return SIM_API_ERR_NULL_PTR;
    sim_conn_t* conn = ctx->conn;
    pthread_mutex_lock(&conn->lock);
    int32_t rc = SIM_API_OK;
    if (conn->broken) {
        pthread_mutex_unlock(&conn->lock);
        return SIM_API_ERR_BROKEN;
    }
    if (use_cam_cfg) {
        if (!conn->cam_inited || conn->cam_width != width ||
            conn->cam_height != height || conn->cam_mode != mode ||
            conn->cam_quality != quality) {
            uint16_t fps = conn->cam_inited ? conn->cam_fps : 0u;
            rc = cam_init_locked(conn, width, height, mode, quality, fps, NULL);
            if (rc != SIM_API_OK) goto done;
        }
    }
    rc = send_frame(conn->fd, SIM_TYPE_GET_FB, NULL, 0);
    if (rc != SIM_API_OK) goto done;
    for (int attempt = 0; attempt < 8; ++attempt) {
        uint8_t type = 0;
        uint8_t* payload = NULL;
        uint32_t plen = 0;
        rc = read_frame(conn->fd, &type, &payload, &plen);
        if (rc != SIM_API_OK) goto done;
        if (type == SIM_TYPE_ERROR) {
            rc = map_error_payload(payload, plen);
            free(payload);
            goto done;
        }
        if (type != SIM_TYPE_FB) {
            free(payload);
            continue;
        }
        if (plen < SIM_FB_HEADER_SIZE) {
            free(payload);
            rc = SIM_API_ERR_FRAME;
            goto done;
        }
        uint32_t seq = rd_u32le(payload + 0);
        uint16_t fw = rd_u16le(payload + 4);
        uint16_t fh = rd_u16le(payload + 6);
        uint8_t fmt = payload[8];
        uint8_t md = payload[9];
        uint8_t q = payload[10];
        uint8_t rsv = payload[11];
        uint64_t capture_ns = rd_u64le(payload + 12);
        uint32_t nbytes = rd_u32le(payload + 20);
        if (fmt != 1 || plen != SIM_FB_HEADER_SIZE + nbytes || nbytes == 0) {
            free(payload);
            rc = SIM_API_ERR_FRAME;
            goto done;
        }
        if (payload[24] != 0xFF || payload[25] != 0xD8 ||
            payload[24 + nbytes - 2] != 0xFF || payload[24 + nbytes - 1] != 0xD9) {
            free(payload);
            rc = SIM_API_ERR_FRAME;
            goto done;
        }
        if (nbytes > cap) {
            free(payload);
            rc = SIM_API_ERR_BUFFER_SMALL;
            goto done;
        }
        memcpy(buf, payload + 24, nbytes);
        meta->seq = seq;
        meta->width = fw;
        meta->height = fh;
        meta->format = fmt;
        meta->mode = md;
        meta->quality = q;
        meta->rsv = rsv;
        meta->capture_ns = capture_ns;
        meta->bytes = nbytes;
        *out_len = nbytes;
        free(payload);
        rc = SIM_API_OK;
        goto done;
    }
    rc = SIM_API_ERR_FRAME;
done:
    if (is_transport_error(rc)) conn->broken = 1;
    pthread_mutex_unlock(&conn->lock);
    return rc;
}

int32_t sim_api_get_imu(sim_api_ctx_t* ctx, sim_api_imu_t* imu) {
    if (!ctx || !ctx->conn) return SIM_API_ERR_NULL_PTR;
    if (!imu) return SIM_API_ERR_NULL_PTR;
    sim_conn_t* conn = ctx->conn;
    pthread_mutex_lock(&conn->lock);
    if (conn->broken) {
        pthread_mutex_unlock(&conn->lock);
        return SIM_API_ERR_BROKEN;
    }
    int32_t rc = send_frame(conn->fd, SIM_TYPE_GET_IMU, NULL, 0);
    if (rc != SIM_API_OK) goto done;
    for (int attempt = 0; attempt < 5; ++attempt) {
        uint8_t type = 0;
        uint8_t* payload = NULL;
        uint32_t plen = 0;
        rc = read_frame(conn->fd, &type, &payload, &plen);
        if (rc != SIM_API_OK) goto done;
        if (type == SIM_TYPE_ERROR) {
            rc = map_error_payload(payload, plen);
            free(payload);
            goto done;
        }
        if (type != SIM_TYPE_IMU || plen != 32) {
            free(payload);
            continue;
        }
        imu->ax = rd_f32le(payload + 0);
        imu->ay = rd_f32le(payload + 4);
        imu->az = rd_f32le(payload + 8);
        imu->gx = rd_f32le(payload + 12);
        imu->gy = rd_f32le(payload + 16);
        imu->gz = rd_f32le(payload + 20);
        imu->ts_ns = rd_u64le(payload + 24);
        free(payload);
        rc = SIM_API_OK;
        goto done;
    }
    rc = SIM_API_ERR_IMU;
done:
    if (is_transport_error(rc)) conn->broken = 1;
    pthread_mutex_unlock(&conn->lock);
    return rc;
}

int32_t sim_api_set_motorspeed(sim_api_ctx_t* ctx, float left_mps, float right_mps) {
    if (!ctx || !ctx->conn) return SIM_API_ERR_NULL_PTR;
    if (!isfinite(left_mps) || !isfinite(right_mps)) return SIM_API_ERR_INVALID_PARAM;
    sim_conn_t* conn = ctx->conn;
    pthread_mutex_lock(&conn->lock);
    if (conn->broken) {
        pthread_mutex_unlock(&conn->lock);
        return SIM_API_ERR_BROKEN;
    }
    uint8_t payload[8];
    wr_f32le(payload + 0, left_mps);
    wr_f32le(payload + 4, right_mps);
    int32_t rc = send_frame(conn->fd, SIM_TYPE_SET_MOTORSPEED, payload, sizeof(payload));
    if (is_transport_error(rc)) conn->broken = 1;
    pthread_mutex_unlock(&conn->lock);
    return rc;
}

int32_t sim_api_set_servo(sim_api_ctx_t* ctx, float servo_deg) {
    if (!ctx || !ctx->conn) return SIM_API_ERR_NULL_PTR;
    if (!isfinite(servo_deg)) return SIM_API_ERR_INVALID_PARAM;
    sim_conn_t* conn = ctx->conn;
    pthread_mutex_lock(&conn->lock);
    if (conn->broken) {
        pthread_mutex_unlock(&conn->lock);
        return SIM_API_ERR_BROKEN;
    }
    uint8_t payload[4];
    wr_f32le(payload, servo_deg);
    int32_t rc = send_frame(conn->fd, SIM_TYPE_SET_SERVO, payload, sizeof(payload));
    if (is_transport_error(rc)) conn->broken = 1;
    pthread_mutex_unlock(&conn->lock);
    return rc;
}

int32_t sim_api_send_processed(sim_api_ctx_t* ctx,
                               const uint8_t* jpeg, uint32_t len,
                               uint16_t width, uint16_t height,
                               uint8_t mode, uint8_t quality,
                               uint32_t seq, uint64_t capture_ns) {
    if (!ctx || !ctx->conn) return SIM_API_ERR_NULL_PTR;
    if (!jpeg) return SIM_API_ERR_NULL_PTR;
    if (len == 0 || width == 0 || height == 0) return SIM_API_ERR_INVALID_PARAM;
    if (mode != 0 && mode != 1) return SIM_API_ERR_INVALID_PARAM;
    if ((uint64_t)len + SIM_FB_HEADER_SIZE > SIM_MAX_PAYLOAD) {
        return SIM_API_ERR_INVALID_PARAM;
    }
    sim_conn_t* conn = ctx->conn;
    pthread_mutex_lock(&conn->lock);
    if (conn->broken) {
        pthread_mutex_unlock(&conn->lock);
        return SIM_API_ERR_BROKEN;
    }
    if (seq == 0) {
        conn->next_proc_seq++;
        seq = conn->next_proc_seq;
    } else if (seq > conn->next_proc_seq) {
        conn->next_proc_seq = seq;
    }
    uint8_t* payload = (uint8_t*)malloc(SIM_FB_HEADER_SIZE + len);
    if (!payload) {
        pthread_mutex_unlock(&conn->lock);
        return SIM_API_ERR_NO_MEMORY;
    }
    wr_u32le(payload + 0, seq);
    wr_u16le(payload + 4, width);
    wr_u16le(payload + 6, height);
    payload[8] = 1;
    payload[9] = mode;
    payload[10] = quality;
    payload[11] = 0;
    wr_u64le(payload + 12, capture_ns);
    wr_u32le(payload + 20, len);
    memcpy(payload + SIM_FB_HEADER_SIZE, jpeg, len);
    int32_t rc = send_frame(conn->fd, SIM_TYPE_PUT_PROC, payload,
                            (uint32_t)(SIM_FB_HEADER_SIZE + len));
    free(payload);
    if (is_transport_error(rc)) conn->broken = 1;
    pthread_mutex_unlock(&conn->lock);
    return rc;
}
