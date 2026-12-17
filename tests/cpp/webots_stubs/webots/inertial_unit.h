#ifndef WB_STUB_INERTIAL_UNIT_H
#define WB_STUB_INERTIAL_UNIT_H
#include "types.h"
void wb_inertial_unit_enable(WbDeviceTag t, int period);
const double* wb_inertial_unit_get_roll_pitch_yaw(WbDeviceTag t);
#endif
