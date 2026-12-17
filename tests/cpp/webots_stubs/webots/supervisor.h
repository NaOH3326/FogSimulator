#ifndef WB_STUB_SUPERVISOR_H
#define WB_STUB_SUPERVISOR_H
#include "types.h"
typedef enum {
  WB_SUPERVISOR_SIMULATION_MODE_PAUSE,
  WB_SUPERVISOR_SIMULATION_MODE_REAL_TIME,
  WB_SUPERVISOR_SIMULATION_MODE_FAST
} WbSimulationMode;
WbNodeRef wb_supervisor_node_get_self(void);
WbNodeRef wb_supervisor_node_get_from_def(const char* def);
WbFieldRef wb_supervisor_node_get_field(WbNodeRef node, const char* field);
void wb_supervisor_field_set_sf_vec3f(WbFieldRef field, const double values[3]);
void wb_supervisor_field_set_sf_rotation(WbFieldRef field, const double values[4]);
void wb_supervisor_node_reset_physics(WbNodeRef node);
void wb_supervisor_simulation_set_mode(WbSimulationMode mode);
#endif
