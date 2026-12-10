#ifndef PIC_BUSINESS_H
#define PIC_BUSINESS_H
#include <stdbool.h>
#include <stdint.h>
#include "cJSON.h"
void eg_pic_reset(void);
void eg_pic_tick(void);
void eg_pic_feed(uint8_t c);
bool eg_pic_busy(void);
void eg_pic_host(const cJSON *msg,const char *kind,const char *id);
#endif
