#ifndef WB_STUB_GYRO_H
#define WB_STUB_GYRO_H
#include "types.h"
void wb_gyro_enable(WbDeviceTag t, int period);
const double* wb_gyro_get_values(WbDeviceTag t);
#endif
