#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "driver/i2s_std.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "voice_sensors.h"
static int64_t ms(void){return esp_timer_get_time()/1000;}
static i2s_chan_handle_t speech_out;
static uint8_t speech_buf[64000];
static unsigned speech_size, speech_used;
static uint32_t speech_checksum;
static int64_t speech_until;
/* RAM-only fixed greeting, independent of the normal speech upload buffer. */
#define GREETING_MAX 24000u
static uint8_t greeting_buf[GREETING_MAX];
static unsigned greeting_size;
static uint32_t greeting_hash;
static unsigned speech_hash(void) {
    uint32_t h=2166136261u;
    for(unsigned i=0;i<speech_used;i++) h=(h^speech_buf[i])*16777619u;
    return h;
}
static int speech_nibble(char c) {
    if(c>='0'&&c<='9')return c-'0';
    if(c>='a'&&c<='f')return c-'a'+10;
    return -1;
}
static esp_err_t speech_play(const uint8_t *samples,unsigned count) {
    esp_err_t e;
    if(!speech_out) {
        i2s_chan_config_t ch=I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_1,I2S_ROLE_MASTER);
        ch.auto_clear=true;
        e=i2s_new_channel(&ch,&speech_out,NULL);if(e!=ESP_OK)return e;
        i2s_std_config_t c={.clk_cfg=I2S_STD_CLK_DEFAULT_CONFIG(16000),
          .slot_cfg=I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT,I2S_SLOT_MODE_STEREO),
          .gpio_cfg={.mclk=I2S_GPIO_UNUSED,.bclk=16,.ws=17,.dout=21,.din=I2S_GPIO_UNUSED}};
        e=i2s_channel_init_std_mode(speech_out,&c);
        if(e!=ESP_OK){i2s_del_channel(speech_out);speech_out=NULL;return e;}
    }
    e=i2s_channel_enable(speech_out);if(e!=ESP_OK)return e;
    int16_t pcm[320];
    for(unsigned off=0;off<count+480;off+=80){
        for(unsigned j=0;j<80;j++){
            int16_t v=off+j<count?((int)samples[off+j]-128)*80:0;
            pcm[4*j]=pcm[4*j+1]=pcm[4*j+2]=pcm[4*j+3]=v;
        }
        size_t n=0;
        e=i2s_channel_write(speech_out,pcm,sizeof(pcm),&n,200);
        if(e!=ESP_OK||n!=sizeof(pcm)){if(e==ESP_OK)e=ESP_FAIL;break;}
    }
    vTaskDelay(pdMS_TO_TICKS(50));
    esp_err_t stop=i2s_channel_disable(speech_out);
    return e==ESP_OK?stop:e;
}
void eg_voice_command(const char *s) {
    if(!strcmp(s,"VOICE?")){puts("VOICE 1 PCM_U8_8KHZ");return;}
    if(eg_rec_active()){puts("VOICE BUSY");return;}
    if(!strcmp(s,"VOICE ABORT")){speech_size=0;speech_used=0;puts("VOICE ABORTED");return;}
    if(!strcmp(s,"VOICE CACHE?")){
        printf("VOICE CACHE %u %08x\n",greeting_size,(unsigned)greeting_hash);return;
    }
    if(!strcmp(s,"VOICE GREET")){
        if(!greeting_size){puts("VOICE CACHE_MISS");return;}
        if(eg_voice_has_buffer()){puts("VOICE BUSY");return;}
        printf("VOICE PLAYING %u\n",greeting_size);
        esp_err_t e=speech_play(greeting_buf,greeting_size);
        printf("VOICE DONE %s\n",esp_err_to_name(e));return;
    }
    if(!strncmp(s,"VOICE BEGIN ",12)){
        unsigned n=0,h=0;char tail;
        if(sscanf(s+12,"%u %x %c",&n,&h,&tail)!=2||!n||n>sizeof(speech_buf)){puts("VOICE BAD_SIZE");return;}
        speech_used=0;speech_size=n;speech_checksum=h;speech_until=ms()+5000;
        puts("VOICE READY");return;
    }
    if(!speech_size||ms()>speech_until){speech_size=0;puts("VOICE EXPIRED");return;}
    if(!strncmp(s,"VOICE DATA ",11)){
        const char *p=s+11;size_t n=strlen(p);
        if(!n||n%2||speech_used+n/2>speech_size){speech_size=0;puts("VOICE BAD_DATA");return;}
        for(size_t j=0;j<n;j+=2){
            int a=speech_nibble(p[j]),b=speech_nibble(p[j+1]);
            if(a<0||b<0){speech_size=0;puts("VOICE BAD_DATA");return;}
            speech_buf[speech_used++]=(uint8_t)((a<<4)|b);
        }
        speech_until=ms()+5000;printf("VOICE GOT %u\n",speech_used);return;
    }
    if(!strcmp(s,"VOICE CACHE")){
        if(speech_size!=speech_used||speech_hash()!=speech_checksum||speech_size>GREETING_MAX){speech_size=0;puts("VOICE CACHE_INVALID");return;}
        memcpy(greeting_buf,speech_buf,speech_size);
        greeting_size=speech_size;greeting_hash=speech_checksum;speech_size=0;
        printf("VOICE CACHE %u %08x\n",greeting_size,(unsigned)greeting_hash);return;
    }
    if(!strcmp(s,"VOICE PLAY")){
        if(speech_size!=speech_used||speech_hash()!=speech_checksum){speech_size=0;puts("VOICE CHECKSUM");return;}
        printf("VOICE PLAYING %u\n",speech_size);
        esp_err_t e=speech_play(speech_buf,speech_size);speech_size=0;
        printf("VOICE DONE %s\n",esp_err_to_name(e));return;
    }
    puts("VOICE BAD_COMMAND");
}


bool eg_voice_has_buffer(void){ if(speech_size && ms()>speech_until) speech_size=0;return speech_size!=0;}
