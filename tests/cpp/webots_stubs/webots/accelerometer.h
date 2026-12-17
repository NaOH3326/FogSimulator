#ifndef WB_STUB_ACCEL_H
#define WB_STUB_ACCEL_H
#include "types.h"
void wb_accelerometer_enable(WbDeviceTag t, int period);
const double* wb_accelerometer_get_values(WbDeviceTag t);
#endif
