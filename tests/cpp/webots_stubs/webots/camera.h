#ifndef WB_STUB_CAMERA_H
#define WB_STUB_CAMERA_H
#include "types.h"
void wb_camera_enable(WbDeviceTag t, int period);
const unsigned char* wb_camera_get_image(WbDeviceTag t);
#endif
