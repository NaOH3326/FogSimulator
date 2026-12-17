#ifndef WB_STUB_ROBOT_H
#define WB_STUB_ROBOT_H
#include "types.h"
void wb_robot_init(void);
int wb_robot_step(int ms);
double wb_robot_get_time(void);
double wb_robot_get_basic_time_step(void);
WbDeviceTag wb_robot_get_device(const char* name);
void wb_robot_cleanup(void);
#endif
