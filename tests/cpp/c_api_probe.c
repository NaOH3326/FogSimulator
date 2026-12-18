#include "c_api.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char **argv) {
    if (argc < 4) {
        fprintf(stderr, "usage: %s <host> <port> <token>\n", argv[0]);
        return 2;
    }
    c_api_sim_config_t cfg;
    cfg.host = argv[1];
    cfg.port = (uint16_t)atoi(argv[2]);
    cfg.token = argv[3];
    cfg.timeout_s = 2;

    c_api_motor_param_t motor_p = {&cfg};
    c_api_motor_runtime_t motor_r;
    c_api_motor_handle_t motor_h;
    c_api_servo_param_t servo_p = {&cfg};
    c_api_servo_runtime_t servo_r;
    c_api_servo_handle_t servo_h;
    c_api_imu_param_t imu_p = {&cfg};
    c_api_imu_runtime_t imu_r;
    c_api_imu_handle_t imu_h;
    c_api_fb_param_t fb_p;
    memset(&fb_p, 0, sizeof(fb_p));
    fb_p.config = &cfg;
    c_api_fb_runtime_t fb_r;
    memset(&fb_r, 0, sizeof(fb_r));
    c_api_fb_handle_t fb_h;
    c_api_processed_param_t proc_p = {&cfg};
    c_api_processed_runtime_t proc_r;
    c_api_processed_handle_t proc_h;

    uint8_t *jpeg = (uint8_t *)malloc(2u * 1024u * 1024u);
    if (!jpeg) return 1;
    fb_r.buf = jpeg;
    fb_r.cap = 2u * 1024u * 1024u;

    int rc = c_api_motor_init(&motor_p, &motor_r, &motor_h);
    if (rc == ERR_OK) rc = c_api_servo_init(&servo_p, &servo_r, &servo_h);
    if (rc == ERR_OK) rc = c_api_imu_init(&imu_p, &imu_r, &imu_h);
    if (rc == ERR_OK) rc = c_api_fb_init(&fb_p, &fb_r, &fb_h);
    if (rc == ERR_OK) rc = c_api_processed_init(&proc_p, &proc_r, &proc_h);
    if (rc != ERR_OK) {
        fprintf(stderr, "init rc=%d\n", rc);
        free(jpeg);
        return 1;
    }
    if (c_api_get_imu(&imu_h) != ERR_OK) return 1;
    printf("imu ts=%llu seq=%u\n", (unsigned long long)imu_r.ts_ns, imu_r.seq);
    if (c_api_get_fb(&fb_h) != ERR_OK) return 1;
    printf("fb seq=%u %ux%u bytes=%u\n", fb_r.seq, fb_r.width, fb_r.height, fb_r.bytes);

    fb_p.width = 64;
    fb_p.height = 36;
    fb_p.gray = 0;
    fb_p.quality = 75;
    rc = c_api_get_fb(&fb_h);
    printf("cam cfg rc=%d\n", rc);

    motor_r.left_mps = 0.25f;
    motor_r.right_mps = -0.5f;
    servo_r.angle_deg = 1.5f;
    if (c_api_set_motorspeed(&motor_h) != ERR_OK) return 1;
    if (c_api_set_servo(&servo_h) != ERR_OK) return 1;
    printf("control ok\n");
    free(jpeg);
    return 0;
}
