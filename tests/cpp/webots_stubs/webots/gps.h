#ifndef WB_STUB_GPS_H
#define WB_STUB_GPS_H
#include "types.h"
void wb_gps_enable(WbDeviceTag t, int period);
const double* wb_gps_get_values(WbDeviceTag t);
#endif
