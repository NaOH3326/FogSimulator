/* Minimal line-follower example for FogSim (C99, POSIX).
 * Usage: ./line_follow <host> <port> <token>
 */
#include "../fogsim_client.h"

#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <time.h>

static volatile sig_atomic_t g_stop = 0;
static void on_sig(int sig) { (void)sig; g_stop = 1; }

static void sleep_ms(int ms) {
  struct timespec ts;
  ts.tv_sec = ms / 1000;
  ts.tv_nsec = (long)(ms % 1000) * 1000000L;
  nanosleep(&ts, NULL);
}

int main(int argc, char** argv) {
  if (argc < 4) {
    fprintf(stderr, "usage: %s <host> <port> <token>\n", argv[0]);
    return 2;
  }
  const char* host = argv[1];
  int port = atoi(argv[2]);
  const char* token = argv[3];
  signal(SIGINT, on_sig);
  signal(SIGTERM, on_sig);

  fogsim_client c;
  memset(&c, 0, sizeof(c));
  c.fd = -1;
  int rc = 0;
  for (int tries = 0; tries < 60 && !g_stop; ++tries) {
    rc = fogsim_connect(&c, host, (uint16_t)port, token);
    if (rc == 0) break;
    if (rc != FOGSIM_ERR_NOT_READY) {
      fprintf(stderr, "connect failed: %d\n", rc);
      return 1;
    }
    sleep_ms(500);
  }
  if (rc != 0) {
    fprintf(stderr, "connect failed after retries: %d\n", rc);
    return 1;
  }

  const size_t cap = 640u * 480u * 3u;
  uint8_t* fb = (uint8_t*)malloc(cap);
  if (!fb) {
    fogsim_close(&c);
    return 1;
  }
  uint32_t last_seq = 0;
  int have_seq = 0;

  while (!g_stop) {
    fogsim_fb_meta meta;
    memset(&meta, 0, sizeof(meta));
    rc = fogsim_get_framebuffer(&c, fb, cap, &meta);
    if (rc == FOGSIM_ERR_NO_FRAME) {
      sleep_ms(20);
      continue;
    }
    if (rc < 0) {
      fprintf(stderr, "get_framebuffer failed: %d\n", rc);
      break;
    }
    if (have_seq && meta.seq == last_seq) {
      sleep_ms(5);
      continue;
    }
    last_seq = meta.seq;
    have_seq = 1;

    int w = meta.width, h = meta.height;
    double sum_x = 0.0, count = 0.0;
    for (int y = h / 2; y < h; y += 2) {
      for (int x = 0; x < w; x += 2) {
        const uint8_t* p = fb + ((size_t)y * w + x) * 3;
        int gray = (p[0] + p[1] + p[2]) / 3;
        if (gray < 90) {
          sum_x += x;
          count += 1.0;
        }
      }
    }
    double servo_deg = 0.0;
    if (count > 10.0) {
      double cx = sum_x / count;
      double err = (cx - w * 0.5) / (w * 0.5); /* left negative */
      servo_deg = -err * 30.0;                 /* positive = turn left */
      if (servo_deg > 30.0) servo_deg = 30.0;
      if (servo_deg < -30.0) servo_deg = -30.0;
    }
    fogsim_set_servo(&c, (float)servo_deg);
    fogsim_set_motorspeed(&c, 0.5f, 0.5f);
    sleep_ms(30);
  }

  fogsim_set_motorspeed(&c, 0.0f, 0.0f);
  fogsim_set_servo(&c, 0.0f);
  free(fb);
  fogsim_close(&c);
  return 0;
}
