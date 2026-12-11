/*
 * R4.1: opt-in bounded INMP441 recording and QMC5883P hardware sample.
 * Recordings are RAM-only; I2S microphone is off whenever capture isn't armed.
 */
#include <stdint.h>
#include <limits.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <math.h>
#include "driver/i2s_std.h"
#include "driver/i2c_master.h"
#include "esp_timer.h"
#include "esp_heap_caps.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/semphr.h"
#include "mbedtls/base64.h"
#include "voice_sensors.h"

#define RATE 16000u
#define PCM_CHUNK 768u
#define PCM_CHUNK_MAX 1536u
#define RECORD_MIN_MS 500u
#define RECORD_MAX_MS 4000u
#define RECORD_MANUAL_MAX_MS 8000u
#define RETAIN_US (90LL*1000000LL)
#define MIC_SDA GPIO_NUM_11
#define MAG_ADDRESS 0x2cu

typedef enum { EMPTY, RECORDING, READY, ERROR } rec_state_t;
static struct {
    rec_state_t state;
    char id[81];
    unsigned ms, bytes;
    int16_t *data;
    const char *code;
    bool cancel,vad,manual,stop;
    unsigned rate;
    int64_t expires_at;
} r;
static SemaphoreHandle_t guard;
static StaticSemaphore_t lock_store;
static i2c_master_bus_handle_t mag_bus;
static i2c_master_dev_handle_t mag_dev;
static bool mag_configured;
static char encoded[PCM_CHUNK_MAX*4u/3u+4u];

static unsigned uint_field(const cJSON *msg,const char *name,unsigned invalid,unsigned limit) {
    const cJSON *v=cJSON_GetObjectItemCaseSensitive(msg,name);
    if(!cJSON_IsNumber(v)||!(v->valuedouble>=0.0&&v->valuedouble<=(double)limit))return invalid;
    unsigned n=(unsigned)v->valuedouble;
    return (double)n==v->valuedouble?n:invalid;
}
static void clear_record(void) {
    if(r.data){memset(r.data,0,(size_t)r.ms*(r.manual?RATE/2:RATE)/1000u*sizeof(*r.data));free(r.data);}
    memset(&r,0,sizeof(r));
}
void eg_sensor_init(void) { guard=xSemaphoreCreateMutexStatic(&lock_store); }
void eg_sensor_tick(void) {
    if(!guard)return;
    xSemaphoreTake(guard,portMAX_DELAY);
    if(r.state!=RECORDING && r.expires_at && esp_timer_get_time()>=r.expires_at)clear_record();
    xSemaphoreGive(guard);
}
bool eg_rec_active(void) {
    if(!guard)return false;
    xSemaphoreTake(guard,portMAX_DELAY);bool active=r.state==RECORDING;xSemaphoreGive(guard);
    return active;
}
static bool rec_stop_requested(void) {
    xSemaphoreTake(guard,portMAX_DELAY);bool stop=r.stop;xSemaphoreGive(guard);
    return stop;
}

static bool rec_cancelled(void) {
    xSemaphoreTake(guard,portMAX_DELAY);bool cancelled=r.cancel;xSemaphoreGive(guard);
    return cancelled;
}

static void capture(void *arg) {
    (void)arg;
    i2s_chan_handle_t mic=NULL;
    const char *error=NULL;
    const unsigned wanted=r.ms*r.rate/1000u;
    const bool manual=r.manual;
    int16_t pending=0;bool half=false;
    unsigned copied=0;
    const bool vad=r.vad;
    bool speech=!vad;
    unsigned quiet=0,loud=0,floor=48;
    const unsigned preroll=3200;
    int16_t min=INT16_MAX,max=INT16_MIN;
    i2s_chan_config_t ch=I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0,I2S_ROLE_MASTER);
    ch.dma_desc_num=4;ch.dma_frame_num=160;
    const i2s_std_config_t c={
        .clk_cfg=I2S_STD_CLK_DEFAULT_CONFIG(RATE),
        .slot_cfg=I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_32BIT,I2S_SLOT_MODE_STEREO),
        .gpio_cfg={.mclk=I2S_GPIO_UNUSED,.bclk=GPIO_NUM_9,.ws=GPIO_NUM_10,
                   .dout=I2S_GPIO_UNUSED,.din=MIC_SDA}
    };
    bool enabled=false;
    if(i2s_new_channel(&ch,NULL,&mic)!=ESP_OK ||
       i2s_channel_init_std_mode(mic,&c)!=ESP_OK ||
       i2s_channel_enable(mic)!=ESP_OK) { error="MIC_I2S_INIT";goto done; }
    enabled=true;
    /* Drop 100 ms for INMP441 clock/data settling. No content is saved yet. */
    int skip=1600;
    int32_t words[320];
    int64_t deadline=esp_timer_get_time()+((int64_t)r.ms+(vad?11000:1500))*1000;
    while(copied<wanted && esp_timer_get_time()<deadline){
        if(rec_cancelled() || (manual && rec_stop_requested()))break;
        size_t count=0;
        esp_err_t e=i2s_channel_read(mic,words,sizeof(words),&count,100);
        if(e!=ESP_OK&&e!=ESP_ERR_TIMEOUT){error="MIC_I2S_READ";break;}
        size_t frames=count/8u;
        if(vad && !skip && frames){
            unsigned sum=0;
            for(size_t i=0;i<frames;i++)sum+=(unsigned)abs((int)(int16_t)(words[2*i]>>16));
            unsigned level=sum/(unsigned)frames;
            bool voiced=level>120 && level>floor*3;
            if(!speech){
                if(voiced){if(++loud>=2)speech=true;}
                else {loud=0;floor=(floor*31+level+1)/32;}
                if(!speech && copied+frames>preroll){
                    unsigned drop=copied+(unsigned)frames-preroll;
                    memmove(r.data,r.data+drop,(copied-drop)*sizeof(*r.data));copied-=drop;
                }
            }else{
                quiet=voiced?0:quiet+1;
                if(quiet>=36 && copied>=4800)break;
            }
        }
        for(size_t frame=0;frame<frames&&copied<wanted;frame++){
            if(skip){--skip;continue;}
            /* Existing H4.1 lead uses INMP441 LEFT slot; signed MSB 16 bits. */
            int16_t sample=(int16_t)(words[frame*2u]>>16);
            if(manual){
                if(!half){pending=sample;half=true;continue;}
                sample=(int16_t)(((int)pending+sample)/2);half=false;
            }
            r.data[copied++]=sample;
            if(sample<min)min=sample;
            if(sample>max)max=sample;
        }
    }
    if(!error && !speech)error="WAKE_NO_SPEECH";
    if(!error && !vad && !manual && copied!=wanted)error="MIC_CAPTURE_INCOMPLETE";
    if(!error && manual && copied<2000u)error="MIC_CAPTURE_TOO_SHORT";
    if(!error && vad){
        for(unsigned i=0;i<copied/2;i++)r.data[i]=(int16_t)(((int)r.data[2*i]+r.data[2*i+1])/2);
        copied/=2;
    }
    if(!error && min==max)error="MIC_NO_SIGNAL";
done:
    if(enabled)i2s_channel_disable(mic);
    if(mic)i2s_del_channel(mic);
    xSemaphoreTake(guard,portMAX_DELAY);
    if(r.cancel) clear_record();
    else {
        if(error){memset(r.data,0,(size_t)wanted*sizeof(*r.data));free(r.data);r.data=NULL;}
        r.bytes=error?0u:copied*2u;r.code=error;if(vad)r.rate=RATE/2;
        r.state=error?ERROR:READY;r.expires_at=esp_timer_get_time()+RETAIN_US;
    }
    xSemaphoreGive(guard);
    vTaskDelete(NULL);
}

static void rec_start(const cJSON *msg,const char *id) {
    const bool manual=cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(msg,"manual"));
    unsigned ms=uint_field(msg,"ms",0,manual?RECORD_MANUAL_MAX_MS:RECORD_MAX_MS);
    const char *err=NULL;
    const bool vad=cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(msg,"vad"));
    if((manual && vad) || ms<(vad?1000u:RECORD_MIN_MS))err="BAD_DURATION";
    else if(!guard)err="MIC_UNAVAILABLE";
    else {
        bool voice_busy=eg_voice_has_buffer();
        xSemaphoreTake(guard,portMAX_DELAY);
        if(r.state!=EMPTY&&!strcmp(r.id,id)){
            if(r.cancel)err="REC_CANCELLING";else if(r.ms!=ms||r.vad!=vad||r.manual!=manual)err="REC_ID_CONFLICT";
        } else if(r.state==RECORDING || voice_busy)err="MIC_BUSY";
        else {
            clear_record();r.ms=ms;r.vad=vad;r.manual=manual;r.rate=manual?RATE/2:RATE;
            r.data=heap_caps_malloc((size_t)ms*r.rate/1000u*sizeof(*r.data),MALLOC_CAP_8BIT);
            if(!r.data){clear_record();err="MIC_NO_MEMORY";}
            else {
                strcpy(r.id,id);r.state=RECORDING;
                if(xTaskCreate(capture,"eg_mic",4096,NULL,4,NULL)!=pdPASS){
                    clear_record();err="MIC_NO_TASK";
                }
            }
        }
        xSemaphoreGive(guard);
    }
    if(err)printf("{\"v\":1,\"type\":\"record_started\",\"id\":\"%s\",\"ok\":false,\"code\":\"%s\"}\n",id,err);
    else printf("{\"v\":1,\"type\":\"record_started\",\"id\":\"%s\",\"ok\":true}\n",id);
}

static void rec_status(const char *id) {
    rec_state_t state=EMPTY;const char *code="REC_NOT_FOUND";unsigned bytes=0,rate=RATE;
    if(guard){
        xSemaphoreTake(guard,portMAX_DELAY);
        if(r.state!=EMPTY&&!strcmp(id,r.id)){state=r.state;code=r.code;bytes=r.bytes;rate=r.rate;}
        xSemaphoreGive(guard);
    }
    const char *name=state==RECORDING?"recording":state==READY?"ready":"error";
    if(code)printf("{\"v\":1,\"type\":\"record_status\",\"id\":\"%s\",\"state\":\"%s\",\"bytes\":%u,\"rate\":%u,\"format\":\"pcm_s16le\",\"code\":\"%s\"}\n",id,name,bytes,rate,code);
    else printf("{\"v\":1,\"type\":\"record_status\",\"id\":\"%s\",\"state\":\"%s\",\"bytes\":%u,\"rate\":%u,\"format\":\"pcm_s16le\"}\n",id,name,bytes,rate);
}
static void rec_chunk(const cJSON *msg,const char *id) {
    unsigned offset=uint_field(msg,"offset",UINT_MAX,RECORD_MAX_MS*RATE/500u);
    unsigned limit=uint_field(msg,"limit",PCM_CHUNK,PCM_CHUNK_MAX);
    if(limit<2u || (limit&1u))limit=PCM_CHUNK;
    unsigned bytes=0;size_t wrote=0;bool eof=false;const char *err=NULL;
    if(!guard)err="MIC_UNAVAILABLE";
    else {
        xSemaphoreTake(guard,portMAX_DELAY);
        if(r.state!=READY||strcmp(r.id,id))err="REC_NOT_READY";
        else if(offset>=r.bytes || (offset&1u))err="BAD_OFFSET";
        else {
            bytes=r.bytes-offset;
            if(bytes>limit)bytes=limit;
            eof=offset+bytes==r.bytes;
            if(mbedtls_base64_encode((uint8_t*)encoded,sizeof(encoded),&wrote,((uint8_t*)r.data)+offset,bytes))err="BASE64_ERROR";
        }
        xSemaphoreGive(guard);
    }
    if(err)printf("{\"v\":1,\"type\":\"record_chunk\",\"id\":\"%s\",\"ok\":false,\"code\":\"%s\"}\n",id,err);
    else printf("{\"v\":1,\"type\":\"record_chunk\",\"id\":\"%s\",\"ok\":true,\"offset\":%u,\"bytes\":%u,\"data_b64\":\"%.*s\",\"eof\":%s}\n",id,offset,bytes,(int)wrote,encoded,eof?"true":"false");
}
static void rec_stop(const char *id) {
    bool ok=false;
    if(guard){
        xSemaphoreTake(guard,portMAX_DELAY);
        if(r.manual && !strcmp(r.id,id) && !r.cancel &&
           (r.state==RECORDING || r.state==READY)){
            r.stop=true;ok=true;
        }
        xSemaphoreGive(guard);
    }
    printf("{\"v\":1,\"type\":\"record_stopped\",\"id\":\"%s\",\"ok\":%s}\n",id,ok?"true":"false");
}

static void rec_release(const char *id) {
    if(guard){
        xSemaphoreTake(guard,portMAX_DELAY);
        if(!strcmp(r.id,id)){
            if(r.state==RECORDING)r.cancel=true;else clear_record();
        }
        xSemaphoreGive(guard);
    }
    printf("{\"v\":1,\"type\":\"record_released\",\"id\":\"%s\",\"ok\":true}\n",id);
}

static esp_err_t mag_write(uint8_t reg,uint8_t val) {
    uint8_t p[2]={reg,val};return i2c_master_transmit(mag_dev,p,sizeof(p),20);
}
static esp_err_t mag_read(uint8_t reg,uint8_t *data,size_t len) {
    return i2c_master_transmit_receive(mag_dev,&reg,1,data,len,20);
}
static const char *mag_prepare(void) {
    if(!mag_bus){
        const i2c_master_bus_config_t bus={.i2c_port=I2C_NUM_0,.sda_io_num=GPIO_NUM_8,.scl_io_num=GPIO_NUM_18,
            .clk_source=I2C_CLK_SRC_DEFAULT,.glitch_ignore_cnt=7,.flags.enable_internal_pullup=true};
        if(i2c_new_master_bus(&bus,&mag_bus)!=ESP_OK)return "I2C_INIT_FAILED";
    }
    if(i2c_master_probe(mag_bus,MAG_ADDRESS,20)!=ESP_OK){mag_configured=false;return "QMC_NOT_FOUND";}
    if(!mag_dev){
        const i2c_device_config_t dev={.dev_addr_length=I2C_ADDR_BIT_LEN_7,.device_address=MAG_ADDRESS,.scl_speed_hz=100000};
        if(i2c_master_bus_add_device(mag_bus,&dev,&mag_dev)!=ESP_OK)return "I2C_DEVICE_FAILED";
    }
    uint8_t chip;
    if(mag_read(0,&chip,1)!=ESP_OK){mag_configured=false;return "QMC_ID_READ_FAILED";}
    if(chip!=0x80){mag_configured=false;return "QMC_ID_MISMATCH";}
    uint8_t mode=0;
    if(mag_configured&&(mag_read(0x0a,&mode,1)!=ESP_OK||(mode&3u)!=3u))mag_configured=false;
    if(!mag_configured){
        /* QST-PD-B002-22 Rev E ?7.2. Real P chip, not 5883L 0x0D. */
        if(mag_write(0x29,0x06)!=ESP_OK || mag_write(0x0b,0x08)!=ESP_OK ||
           mag_write(0x0a,0xc3)!=ESP_OK)return "QMC_CONFIG_FAILED";
        mag_configured=true;
    }
    return NULL;
}
static int16_t signed_axis(const uint8_t *b) { return (int16_t)((uint16_t)b[0]|((uint16_t)b[1]<<8)); }
static void compass(const char *id) {
    const char *err=mag_prepare();uint8_t data[6];
    if(!err){
        uint8_t st=0;
        for(unsigned i=0;i<10;i++){
            if(mag_read(0x09,&st,1)!=ESP_OK){err="QMC_STATUS_READ_FAILED";break;}
            if(st&2u){err="QMC_OVERFLOW";break;}
            if(st&1u)break;
            vTaskDelay(pdMS_TO_TICKS(12));
        }
        if(!err&&!(st&1u))err="QMC_NOT_READY";
        if(!err&&mag_read(0x01,data,sizeof(data))!=ESP_OK)err="QMC_DATA_READ_FAILED";
        if(!err){
            int x=signed_axis(data),y=signed_axis(data+2),z=signed_axis(data+4);
            if(abs(x)>30000||abs(y)>30000||abs(z)>30000)err="QMC_OVERFLOW";
            else if(x==0&&y==0)err="QMC_NO_HORIZONTAL_SIGNAL";
            else{
                float heading=atan2f((float)y,(float)x)*57.2957795f;
                if(heading<0)heading+=360.0f;
                if(heading>=359.995f)heading=0;
                printf("{\"v\":1,\"type\":\"compass\",\"id\":\"%s\",\"ok\":true,\"chip\":\"QMC5883P\",\"x\":%d,\"y\":%d,\"z\":%d,\"heading_deg\":%.2f,\"calibrated\":false}\n",id,x,y,z,(double)heading);
                return;
            }
        }
    }
    printf("{\"v\":1,\"type\":\"compass\",\"id\":\"%s\",\"ok\":false,\"code\":\"%s\"}\n",id,err);
}
bool eg_sensor_command(const cJSON *msg,const char *kind,const char *id) {
    if(!strcmp(kind,"record_start"))rec_start(msg,id);
    else if(!strcmp(kind,"record_status"))rec_status(id);
    else if(!strcmp(kind,"record_chunk"))rec_chunk(msg,id);
    else if(!strcmp(kind,"record_stop"))rec_stop(id);
    else if(!strcmp(kind,"record_release"))rec_release(id);
    else if(!strcmp(kind,"get_compass"))compass(id);
    else return false;
    return true;
}
