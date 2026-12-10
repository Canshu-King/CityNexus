#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include "driver/uart.h"
#include "esp_timer.h"
#include "board_gnss.h"
#include "gnss_nmea.h"
#include "pins.h"

#define GNSS_UART UART_NUM_2
#define MAX_AGE_MS 5000

static bool ready, valid;
static int64_t seen=-1, fixed=-1, next_report;
static double latitude,longitude;
static char line[120];
static size_t used;
static bool collecting;

static int64_t ms(void){return esp_timer_get_time()/1000;}
static const char *state(int64_t t){
    if(!ready)return "uart_error";
    if(seen<0||t-seen>MAX_AGE_MS)return "no_data";
    if(!valid||fixed<0||t-fixed>MAX_AGE_MS)return "acquiring";
    return "fixed";
}
void eg_gnss_init(void){
    const uart_config_t c={.baud_rate=9600,.data_bits=UART_DATA_8_BITS,.parity=UART_PARITY_DISABLE,
        .stop_bits=UART_STOP_BITS_1,.flow_ctrl=UART_HW_FLOWCTRL_DISABLE,.source_clk=UART_SCLK_DEFAULT};
    ready=uart_param_config(GNSS_UART,&c)==ESP_OK &&
        uart_set_pin(GNSS_UART,UART_PIN_NO_CHANGE,PIN_GPS_RX,UART_PIN_NO_CHANGE,UART_PIN_NO_CHANGE)==ESP_OK &&
        uart_driver_install(GNSS_UART,2048,0,0,NULL,0)==ESP_OK;
}
void eg_gnss_tick(void){
    if(ready){
        uint8_t b[96];int n=uart_read_bytes(GNSS_UART,b,sizeof(b),0);
        for(int i=0;i<n;i++){
            char c=(char)b[i];
            if(c=='$'){used=0;collecting=true;}
            if(!collecting)continue;
            if(c=='\r'||c=='\n'){
                collecting=false;line[used]=0;
                double lat,lon;bool fix;
                if(eg_rmc(line,&fix,&lat,&lon)){
                    seen=ms();valid=fix;
                    if(fix){latitude=lat;longitude=lon;fixed=seen;}
                }
            }else if(used<sizeof(line)-1 && c)line[used++]=c;
            else collecting=false;
        }
    }
    int64_t t=ms();
    if(t>=next_report){
        next_report=t+1500;
        printf("{\"v\":1,\"type\":\"gps_status\",\"state\":\"%s\"}\n",state(t));
    }
}
void eg_gnss_get(const char *id){
    int64_t t=ms();const char *s=state(t);
    if(s[0]=='f')printf("{\"v\":1,\"type\":\"gps\",\"id\":\"%s\",\"state\":\"fixed\",\"crs\":\"WGS84\",\"age_ms\":%u,\"lat\":%.7f,\"lon\":%.7f}\n",
        id,(unsigned)(t-fixed),latitude,longitude);
    else printf("{\"v\":1,\"type\":\"gps\",\"id\":\"%s\",\"state\":\"%s\"}\n",id,s);
}
