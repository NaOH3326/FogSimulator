/* Runtime probe for the C99 client against a live gateway. */
#define _POSIX_C_SOURCE 200809L
#include "../../user/api/c/fogsim_api.h"
#include <stdio.h>
#include <string.h>
#include <stdlib.h>

int main(int argc, char** argv) {
  if (argc < 4) {
    fprintf(stderr, "usage: %s <host> <port> <token>\n", argv[0]);
    return 2;
  }
  fogsim_client c;
  memset(&c, 0, sizeof(c));
  c.fd = -1;
  int rc = fogsim_connect(&c, argv[1], (uint16_t)atoi(argv[2]), argv[3]);
  if (rc != 0) {
    fprintf(stderr, "connect rc=%d\n", rc);
    return 1;
  }
  fogsim_imu imu;
  memset(&imu, 0, sizeof(imu));
  rc = fogsim_get_imu(&c, &imu);
  if (rc != 0) {
    fprintf(stderr, "get_imu rc=%d\n", rc);
    fogsim_close(&c);
    return 1;
  }
  printf("imu ax=%.3f az=%.3f ts=%llu\n", imu.ax, imu.az,
         (unsigned long long)imu.ts_ns);
  size_t cap = 640u * 480u * 3u;
  uint8_t* buf = (uint8_t*)malloc(cap);
  fogsim_fb_meta meta;
  memset(&meta, 0, sizeof(meta));
  rc = fogsim_get_framebuffer(&c, buf, cap, &meta);
  if (rc != 0) {
    fprintf(stderr, "get_fb rc=%d\n", rc);
    free(buf);
    fogsim_close(&c);
    return 1;
  }
  printf("fb seq=%u %ux%u bytes=%u fmt=%u px0=%u,%u,%u cap=%llu\n", meta.seq,
         meta.width, meta.height, meta.bytes, meta.format, buf[0], buf[1], buf[2],
         (unsigned long long)meta.capture_ns);
  fogsim_cam_config cfg;
  memset(&cfg, 0, sizeof(cfg));
  rc = fogsim_cam_init(&c, 64, 36, 0, 75, &cfg);
  if (rc != 0) {
    fprintf(stderr, "cam_init rc=%d\n", rc);
    free(buf);
    fogsim_close(&c);
    return 1;
  }
  printf("cam=%u,%u,%u,%u\n", cfg.width, cfg.height, cfg.mode, cfg.quality);
  rc = fogsim_set_servo(&c, 1.5f);
  if (rc == 0) rc = fogsim_set_motorspeed(&c, 0.25f, -0.5f);
  if (rc != 0) {
    fprintf(stderr, "set rc=%d\n", rc);
    free(buf);
    fogsim_close(&c);
    return 1;
  }
  free(buf);
  fogsim_close(&c);
  return 0;
}
