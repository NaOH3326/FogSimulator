#ifndef WB_STUB_MOTOR_H
#define WB_STUB_MOTOR_H
#include "types.h"
void wb_motor_set_position(WbDeviceTag t, double position);
void wb_motor_set_velocity(WbDeviceTag t, double velocity);
#endif
