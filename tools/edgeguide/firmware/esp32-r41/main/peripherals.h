#ifndef EG_PERIPHERALS_H
#define EG_PERIPHERALS_H
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"
typedef struct { bool rtc_valid, rtc_osf, compass_valid, gps_fix, gps_seen, mic_valid;
    char time[40]; float temp_c, heading, lat, lon, mic_db; unsigned sats; int encoder;
} eg_sensor_t;
extern eg_sensor_t sensor;
void periph_init(void);
void eg_encoder_task_start(void);
void eg_mic_task_start(void);
void periph_poll(int64_t ms);
esp_err_t eg_i2c_start(void);
void eg_i2c_scan(void);
esp_err_t eg_gps_start(void);
esp_err_t eg_encoder_start(void);
int eg_encoder_take(void);
bool eg_encoder_press(void);
esp_err_t eg_mic_start(void);
void eg_record(void);
void eg_dump(void);
esp_err_t eg_amp_start(void);
esp_err_t eg_amp_tone(void);
esp_err_t eg_lcd_start(void);
void eg_lcd_show(bool link,uint8_t mode);
#endif
