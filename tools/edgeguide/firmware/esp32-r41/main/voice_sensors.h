#ifndef EG_VOICE_SENSORS_H
#define EG_VOICE_SENSORS_H
#include <stdbool.h>
#include "cJSON.h"
void eg_sensor_init(void);
void eg_sensor_tick(void);
bool eg_sensor_command(const cJSON *msg,const char *kind,const char *id);
bool eg_rec_active(void);
void eg_voice_command(const char *s);
bool eg_voice_has_buffer(void);
#endif
