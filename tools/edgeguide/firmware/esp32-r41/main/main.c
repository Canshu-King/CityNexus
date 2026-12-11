/* EdgeGuide UART DIAG D1, ESP-IDF 5.5.1, ESP32-S3, V7 wiring.
 * UART0 = CH343 console, UART1 = real external link, no loopback.
 * No Wi-Fi or peripherals, no automatic product polling. OE default LOW.
 */
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include "peripherals.h"
#include "voice_sensors.h"
#include "pic_business.h"
esp_err_t eg_trip_display(const char *station,const char *times,const char *summary);
static bool display_requested;
static char trip_station[33], trip_times[18];
static int64_t depart_ms=-1, last_draw=-1;
#include <string.h>
#include <inttypes.h>
#include "driver/gpio.h"
#include "driver/uart.h"
#include "board_gnss.h"
#include "driver/i2s_std.h"
#include "esp_adc/adc_oneshot.h"
#include "esp_err.h"
#include "esp_timer.h"
#include "esp_rom_sys.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/queue.h"
#define OE GPIO_NUM_38
#define RX GPIO_NUM_39
#define TX GPIO_NUM_40
#define U UART_NUM_1
#define CON UART_NUM_0
#define RAW_COUNT 6u
#define PING_COUNT 6u
static QueueHandle_t events;
static volatile uint32_t edges;
static bool edge_ok, active;
static int baud=4800;
static int64_t started, next_send, oe_hold_until;
static unsigned phase, raw_attempts, ping_attempts;
static uint32_t received, beacons, pongs, frame_errors, parity_errors, overflow, breaks, send_errors;
static uint32_t listen_bytes, listen_edges, listen_beacons;
static uint8_t win[6], win_n, sent[PING_COUNT+1], seen[PING_COUNT+1];
static const uint8_t beacon[6]={0xd3,0x6c,0x55,0xaa,0x00,0xff};
static int64_t ms(void) { return esp_timer_get_time()/1000; }
#ifdef EDGEGUIDE_EC11_PRESS
#include "pins.h"
#include "esp_random.h"
static bool ec11_ready, ec11_released;
static int ec11_raw, ec11_stable;
static int64_t ec11_since;
static uint32_t ec11_nonce, ec11_counter;
static void ec11_init(void) {
    const gpio_config_t cfg={.pin_bit_mask=1ULL<<PIN_ENC_SW,.mode=GPIO_MODE_INPUT,
      .pull_up_en=GPIO_PULLUP_ENABLE,.pull_down_en=GPIO_PULLDOWN_DISABLE,.intr_type=GPIO_INTR_DISABLE};
    ec11_ready=gpio_config(&cfg)==ESP_OK;
    if(!ec11_ready) return;
    ec11_raw=gpio_get_level(PIN_ENC_SW);
    ec11_stable=-1;
    ec11_since=ms();
    ec11_nonce=esp_random();
}
static void ec11_tick(void) {
    if(!ec11_ready) return;
    const int raw=gpio_get_level(PIN_ENC_SW);
    const int64_t now=ms();
    if(raw!=ec11_raw){ec11_raw=raw;ec11_since=now;return;}
    if(raw==ec11_stable || now-ec11_since<35) return;
    ec11_stable=raw;
    if(raw){ec11_released=true;return;}
    /* A low line at startup, a held switch, or an A/B edge cannot submit. */
    if(!ec11_released) return;
    ec11_released=false;
    printf("{\"v\":1,\"type\":\"event\",\"id\":\"ec11-%08" PRIx32 "-%" PRIu32 "\",\"source\":\"ec11\",\"action\":\"PRESS\"}\n",
       ec11_nonce,++ec11_counter);
}
#endif

static uint8_t crc8(const uint8_t *p,unsigned n) {
    uint8_t c=0;
    while(n--) {
        c^=*p++;
        for(unsigned i=0;i<8;i++) c=(uint8_t)((c&0x80u)?((unsigned)c<<1)^7u:((unsigned)c<<1));
    }
    return c;
}
static void edge_isr(void *arg) { (void)arg; ++edges; }
static void print_hex(const char *prefix,const uint8_t *p,size_t n) {
    printf("%s",prefix);
    for(size_t i=0;i<n;i++) printf(" %02X",(unsigned)p[i]);
    putchar('\n');
}
static void observe(uint8_t b) {
    if(win_n<sizeof(win)) win[win_n++]=b;
    else { memmove(win,win+1,sizeof(win)-1); win[sizeof(win)-1]=b; }
    if(win_n!=sizeof(win)) return;
    if(!memcmp(win,beacon,sizeof(win))) {
        ++beacons; printf("BEACON OK # %" PRIu32 "\n",beacons);
    }
    if(win[0]==0xa5 && win[1]==0x5a && win[2]==0 && win[3]==0x81 &&
        win[5]==crc8(win+2,3) && win[4]>0 && win[4]<=PING_COUNT && sent[win[4]] && !seen[win[4]]) {
        seen[win[4]]=1; ++pongs; printf("PONG OK seq=%u\n",(unsigned)win[4]);
    }
}
static void drain(void) {
    uart_event_t ev;
    while(xQueueReceive(events,&ev,0)==pdTRUE) {
        switch(ev.type) {
            case UART_FRAME_ERR: ++frame_errors; puts("UART FRAME_ERR"); break;
            case UART_PARITY_ERR: ++parity_errors; puts("UART PARITY_ERR"); break;
            case UART_FIFO_OVF: case UART_BUFFER_FULL:
                ++overflow; puts("UART OVERFLOW; RX data may be lost"); uart_flush_input(U); win_n=0; break;
            case UART_BREAK: ++breaks; puts("UART BREAK"); break;
            default: break;
        }
    }
    uint8_t b[128];
    int n=uart_read_bytes(U,b,sizeof(b),0);
    if(n>0 && active) {
        received+=(uint32_t)n; print_hex("RX",b,(size_t)n);
        for(int i=0;i<n;i++) observe(b[i]);
    }
}
static bool send_bytes(const uint8_t *p,size_t n) {
    print_hex("TX",p,n);
    /* Keep PIC software RX margin. Max burst ~80 ms at 1200. */
    for(size_t i=0;i<n;i++) {
        if(uart_write_bytes(U,p+i,1)!=1 || uart_wait_tx_done(U,pdMS_TO_TICKS(100))!=ESP_OK) {
            ++send_errors; puts("TX ERROR"); return false;
        }
        if(i+1<n) esp_rom_delay_us(2000);
    }
    return true;
}
static void summary(const char *why) {
    printf("LISTEN_RESULT bytes=%" PRIu32 " edges=%" PRIu32 " edge_counter=%s beacons=%" PRIu32 "\n",
           listen_bytes,listen_edges,edge_ok?"OK":"UNAVAILABLE",listen_beacons);
    printf("RESULT baud=%d raw_bursts=%u ping_sent=%u pong_ok=%" PRIu32 " rxbytes=%" PRIu32
           " edges=%" PRIu32 " beacons=%" PRIu32 " frame_err=%" PRIu32 " parity_err=%" PRIu32
           " overflow=%" PRIu32 " breaks=%" PRIu32 " tx_errors=%" PRIu32 "\n",
           baud,raw_attempts,ping_attempts,pongs,received,edges,beacons,frame_errors,parity_errors,overflow,breaks,send_errors);
    printf("DIAG END %s | OE_GPIO=%d\n",why,gpio_get_level(OE));
}
static void stop(const char *why) {
    if(edge_ok) gpio_intr_disable(RX);
    esp_err_t e=gpio_set_level(OE,0);
    if(e!=ESP_OK) printf("OE DISABLE ERROR %s; disconnect power\n",esp_err_to_name(e));
    bool was=active; active=false;
    if(was) summary(why); else printf("OE_GPIO=%d\n",gpio_get_level(OE));
}
static void start(int speed) {
    if(active) { puts("BUSY; STOP first"); return; }
    gpio_set_level(OE,0);
    esp_err_t e=uart_set_baudrate(U,(uint32_t)speed);
    if(e!=ESP_OK) { printf("BAUD ERROR %s\n",esp_err_to_name(e)); return; }
    baud=speed; uart_flush_input(U); xQueueReset(events);
    received=beacons=pongs=frame_errors=parity_errors=overflow=breaks=send_errors=0;
    listen_bytes=listen_edges=listen_beacons=0;
    raw_attempts=ping_attempts=0; win_n=0;
    memset(sent,0,sizeof(sent)); memset(seen,0,sizeof(seen));
    edges=0; phase=0;
    e=gpio_set_level(OE,1);
    if(e!=ESP_OK) { printf("OE ERROR %s\n",esp_err_to_name(e)); stop("OE ERROR"); return; }
    /* Discard switching transients; OE readback is only ESP pin level. */
    vTaskDelay(pdMS_TO_TICKS(150)); uart_flush_input(U); xQueueReset(events);
    if(edge_ok && gpio_intr_enable(RX)!=ESP_OK) { edge_ok=false; puts("WARN RX edge counter unavailable"); }
    active=true; started=ms(); next_send=started+4000;
    printf("DIAG START baud=%d OE_GPIO=%d | phase 1 LISTEN 4s | edge_counter=%s\n",baud,gpio_get_level(OE),edge_ok?"OK":"UNAVAILABLE");
}
static void advance(void) {
    if(!active) return;
    int64_t t=ms();
    if(t-started>=20000) { stop("TIMEOUT"); return; }
    if(t<next_send) return;
    if(phase==0) {
        listen_bytes=received; listen_edges=edges; listen_beacons=beacons;
        puts("PHASE 2 RAW: 6 bursts of 0x55; PIC L0/L1 should latch"); phase=1;
    }
    if(phase==1 && raw_attempts<RAW_COUNT) {
        const uint8_t raw[6]={0x55,0x55,0x55,0x55,0x55,0x55};
        ++raw_attempts; send_bytes(raw,sizeof(raw)); next_send=ms()+427;
        return;
    }
    if(phase==1) { phase=2; puts("PHASE 3 PING: PIC L2 valid CRC, L5 local PONG TX"); }
    if(phase==2 && ping_attempts<PING_COUNT) {
        uint8_t seq=(uint8_t)(++ping_attempts),p[6]={0xa5,0x5a,0,0x01,seq,0};
        p[5]=crc8(p+2,3); sent[seq]=1;
        if(!send_bytes(p,sizeof(p))) sent[seq]=0;
        next_send=ms()+593; return;
    }
    stop("COMPLETE");
}
static void oe_test(void) {
    /* open-drain release + weak internal pullup: if the 10k pulldown at the
     * OE node is really connected, the pad must read 0 (45k pulls vs 10k down
     * -> ~0.6V, below VIL). Reading 1 means the wire is open or no pulldown. */
    gpio_config_t od={.pin_bit_mask=1ULL<<OE,.mode=GPIO_MODE_INPUT_OUTPUT_OD,.pull_up_en=GPIO_PULLUP_ENABLE};
    gpio_config(&od);
    gpio_set_level(OE,1);
    vTaskDelay(pdMS_TO_TICKS(5));
    int od1=gpio_get_level(OE);
    gpio_set_level(OE,0);
    vTaskDelay(pdMS_TO_TICKS(5));
    int od0=gpio_get_level(OE);
    /* flyback: push-pull high 100us, then float w/o pulls; 10k pulldown should
     * discharge within microseconds, open wire keeps high for a while. */
    gpio_config_t pp={.pin_bit_mask=1ULL<<OE,.mode=GPIO_MODE_INPUT_OUTPUT,.pull_up_en=GPIO_PULLUP_DISABLE,.pull_down_en=GPIO_PULLDOWN_DISABLE};
    gpio_config(&pp); gpio_set_level(OE,1);
    esp_rom_delay_us(100);
    gpio_config_t fl={.pin_bit_mask=1ULL<<OE,.mode=GPIO_MODE_INPUT,.pull_up_en=GPIO_PULLUP_DISABLE,.pull_down_en=GPIO_PULLDOWN_DISABLE};
    gpio_config(&fl);
    int fb0=gpio_get_level(OE);
    esp_rom_delay_us(20);
    int fb1=gpio_get_level(OE);
    esp_rom_delay_us(200);
    int fb2=gpio_get_level(OE);
    /* restore safe state: output, low, pulldown */
    gpio_config_t df={.pin_bit_mask=1ULL<<OE,.mode=GPIO_MODE_INPUT_OUTPUT,.pull_down_en=GPIO_PULLDOWN_ENABLE};
    gpio_set_level(OE,0); gpio_config(&df); gpio_set_level(OE,0);
    printf("OE TEST: OD_release=%d OD_low=%d flyback=%d%d%d\n",od1,od0,fb0,fb1,fb2);
    if(od1==0) puts("VERDICT: GPIO38->OE node CONNECTED (10k pulldown visible)");
    else puts("VERDICT: GPIO38->OE node OPEN or pulldown missing -> check E57 wire / B57 10k");
    if(fb0&&fb1&&fb2) puts("WARN: flyback never fell; node floats -> wire likely open");
}
static void poll_rx(void) {
    gpio_set_level(OE,1);
    vTaskDelay(pdMS_TO_TICKS(5));
    int64_t t1=esp_timer_get_time()+2000000;
    unsigned long n=0,hi=0,ch=0; int last=gpio_get_level(RX);
    while(esp_timer_get_time()<t1) {
        for(int k=0;k<1000;k++){ int v=gpio_get_level(RX); n++; hi+=(unsigned)v; if(v!=last){ch++;last=v;} }
        vTaskDelay(1);
    }
    gpio_set_level(OE,0);
    printf("POLL 2s (OE=1): samples=%lu high_pct=%lu changes=%lu\n",
        n,(hi*100ul)/n,ch);
    puts("VERDICT: changes>100 means signal IS moving on GPIO39; changes=0 means pin never moved");
}
static void pull_probe(int pin,const char *name) {
    /* TXS0108E has a 10k pullup on every I/O to its side's VCC, but ONLY while
     * the chip is enabled (OE high). Force OE=1 here, else the probe measures
     * a powered-down chip and always reads LOW. */
    gpio_set_level(OE,1);
    vTaskDelay(pdMS_TO_TICKS(5));
    int was_baud=baud;
    uart_driver_delete(U);
    gpio_config_t in={.pin_bit_mask=1ULL<<pin,.mode=GPIO_MODE_INPUT,.pull_up_en=GPIO_PULLUP_DISABLE,.pull_down_en=GPIO_PULLDOWN_ENABLE};
    gpio_config(&in);
    vTaskDelay(pdMS_TO_TICKS(10));
    unsigned long n=0,hi=0,ch=0; int last=gpio_get_level(pin);
    int64_t t1=esp_timer_get_time()+1000000;
    while(esp_timer_get_time()<t1) {
        for(int k=0;k<500;k++){ int v=gpio_get_level(pin); n++; hi+=(unsigned)v; if(v!=last){ch++;last=v;} }
        vTaskDelay(1);
    }
    printf("PULLDOWN %s(GPIO%d): final=%d high_pct=%lu changes=%lu\n",name,pin,last,(hi*100ul)/n,ch);
    if(last==1) printf("VERDICT %s: pulled HIGH by the 10k -> that side's VCC is LIVE, wire reaches chip\n",name);
    else printf("VERDICT %s: stuck LOW -> VCC of that side missing OR wire to chip open\n",name);
    /* restore UART1 on real pins */
    uart_config_t c={.baud_rate=was_baud,.data_bits=UART_DATA_8_BITS,.parity=UART_PARITY_DISABLE,
      .stop_bits=UART_STOP_BITS_1,.flow_ctrl=UART_HW_FLOWCTRL_DISABLE,.source_clk=UART_SCLK_DEFAULT};
    uart_param_config(U,&c);
    uart_set_pin(U,TX,RX,UART_PIN_NO_CHANGE,UART_PIN_NO_CHANGE);
    uart_driver_install(U,2048,0,64,&events,0);
    xQueueReset(events);
    gpio_set_level(OE,0);
    puts("UART1 restored, OE back LOW");
}
static void adc_probe(int ch,int pin) {
    adc_oneshot_unit_handle_t h=NULL;
    adc_oneshot_unit_init_cfg_t ic={.unit_id=ADC_UNIT_1};
    if(adc_oneshot_new_unit(&ic,&h)!=ESP_OK) { puts("ADC unit init failed"); return; }
    adc_oneshot_chan_cfg_t cc={.atten=ADC_ATTEN_DB_12,.bitwidth=ADC_BITWIDTH_12};
    if(adc_oneshot_config_channel(h,(adc_channel_t)ch,&cc)!=ESP_OK) { puts("ADC chan cfg failed"); adc_oneshot_del_unit(h); return; }
    int mn=4095,mx=0,sum=0,n=0;
    int64_t t1=esp_timer_get_time()+1500000;
    while(esp_timer_get_time()<t1) {
        int v=0;
        if(adc_oneshot_read(h,(adc_channel_t)ch,&v)==ESP_OK){ if(v<mn)mn=v; if(v>mx)mx=v; sum+=v; n++; }
        vTaskDelay(1);
    }
    adc_oneshot_del_unit(h);
    if(!n) { puts("ADC read failed"); return; }
    printf("ADC pin%d: raw min=%d max=%d avg=%d (4095 ~ 3.1V+)\n",pin,mn,mx,sum/n);
    if(mx>3800) printf("VERDICT: pin%d sees ~3.3V -> rail LIVE\n",pin);
    else if(mx<200) printf("VERDICT: pin%d dead 0V -> rail has NO power\n",pin);
    else printf("VERDICT: pin%d intermediate level (weak contact?)\n",pin);
}
static bool level_mode=false;
static void level_set(int v) {
    if(active) { puts("BUSY; STOP first"); return; }
    if(!level_mode) { uart_driver_delete(U); level_mode=true; }
    gpio_config_t o={.pin_bit_mask=1ULL<<TX,.mode=GPIO_MODE_OUTPUT};
    gpio_config(&o);
    gpio_set_level(TX,v);
    printf("GPIO40 LEVEL=%d (UART1 stopped). OE_GPIO=%d. Measure A2/B2 now.\n",v,gpio_get_level(OE));
}
static void level_off(void) {
    if(!level_mode) { puts("LEVEL not active"); return; }
    level_mode=false;
    uart_config_t c={.baud_rate=baud,.data_bits=UART_DATA_8_BITS,.parity=UART_PARITY_DISABLE,
      .stop_bits=UART_STOP_BITS_1,.flow_ctrl=UART_HW_FLOWCTRL_DISABLE,.source_clk=UART_SCLK_DEFAULT};
    uart_param_config(U,&c);
    uart_set_pin(U,TX,RX,UART_PIN_NO_CHANGE,UART_PIN_NO_CHANGE);
    uart_driver_install(U,2048,0,64,&events,0);
    xQueueReset(events);
    puts("UART1 restored");
}

static bool business;
static bool id_valid(const char *s) {
    if(!s||!s[0]||strlen(s)>80)return false;
    for(;*s;s++) if(!((*s>='a'&&*s<='z')||(*s>='A'&&*s<='Z')||(*s>='0'&&*s<='9')||*s=='_'||*s=='-')) return false;
    return true;
}
static const char *string_value(const cJSON *o,const char *name){
    const cJSON *v=cJSON_GetObjectItemCaseSensitive(o,name);
    return cJSON_IsString(v)?v->valuestring:NULL;
}
static bool change_pic_mode(bool enabled){
    if(enabled==business)return true;
    if(active||oe_hold_until||level_mode||eg_pic_busy())return false;
    if(gpio_set_level(OE,0)!=ESP_OK)return false;
    int old_baud=baud;
    if(uart_set_baudrate(U,enabled?1200:4800)!=ESP_OK)return false;
    uart_flush_input(U);xQueueReset(events);eg_pic_reset();
    if(enabled&&gpio_set_level(OE,1)!=ESP_OK){
        uart_set_baudrate(U,old_baud);return false;
    }
    business=enabled;baud=enabled?1200:4800;
    if(enabled){vTaskDelay(pdMS_TO_TICKS(150));uart_flush_input(U);}
    else puts("{\"v\":1,\"type\":\"wake_state\",\"ready\":false}");
    return true;
}
static void command_json(const char *s){
    cJSON *msg=cJSON_ParseWithOpts(s,NULL,true);
    if(!msg)return;
    const cJSON *v=cJSON_GetObjectItemCaseSensitive(msg,"v");
    const char *kind=string_value(msg,"type"),*id=string_value(msg,"id");
    if(cJSON_IsNumber(v)&&v->valuedouble==1&&kind&&id_valid(id)){
        if(!strcmp(kind,"wake_enable")){
            const cJSON *arg=cJSON_GetObjectItemCaseSensitive(msg,"enabled");
            bool ok=cJSON_IsBool(arg)&&change_pic_mode(cJSON_IsTrue(arg));
            printf("{\"v\":1,\"type\":\"wake_enabled\",\"id\":\"%s\",\"ok\":%s,\"enabled\":%s}\n",
                   id,ok?"true":"false",business?"true":"false");
        } else if(!strcmp(kind,"get_capabilities")){
            printf("{\"v\":1,\"type\":\"capabilities\",\"id\":\"%s\",\"firmware\":\"EdgeGuide-CityNexus-R4.1-Voice\",\"board_vad\":true,\"record_stop\":true,\"greeting_cache\":true,\"record_chunk_max\":1536,\"record\":true,\"compass\":true,\"wake_enabled\":%s}\n",id,business?"true":"false");
        } else if(!strcmp(kind,"get_gps")){
            eg_gnss_get(id);
        } else if(!strcmp(kind,"get_status")||!strcmp(kind,"sync_journey")){
            if(business)eg_pic_host(msg,kind,id);
            else printf("{\"v\":1,\"type\":\"ack\",\"id\":\"%s\",\"ok\":false,\"code\":\"PIC_MODE_DISABLED\",\"pic_applied\":false}\n",id);
        } else if(!eg_sensor_command(msg,kind,id)){
            printf("{\"v\":1,\"type\":\"error\",\"id\":\"%s\",\"code\":\"UNSUPPORTED_COMMAND\"}\n",id);
        }
    }
    cJSON_Delete(msg);
}
static void pic_drain_r41(void){
    uart_event_t ev;
    while(xQueueReceive(events,&ev,0)==pdTRUE){
        if(ev.type==UART_FIFO_OVF||ev.type==UART_BUFFER_FULL)uart_flush_input(U);
    }
    uint8_t b[96];int n=uart_read_bytes(U,b,sizeof(b),0);
    for(int i=0;i<n;i++)eg_pic_feed(b[i]);
    eg_pic_tick();
}
static void command(const char *s) {
    if(s[0]=='{'){command_json(s);return;}
    if(!strncmp(s,"VOICE",5)){
        if(active || oe_hold_until || (business&&eg_pic_busy()))puts("VOICE BUSY");
        else eg_voice_command(s);
        return;
    }
    if(eg_rec_active()){puts("MIC RECORDING; legacy diagnostics are paused");return;}
    if(business){puts("PIC BUSINESS MODE; use wake_enable false for legacy commands");return;}
    if(!strncmp(s,"TRIP ",5) && strcmp(s,"TRIP DISPLAY")){
        unsigned req=0;
        int remaining=-1;
        int offset=0;
        char times[18]={0};
        if(sscanf(s+5,"%u %d %17s %n",&req,&remaining,times,&offset)!=3 || offset==0 || remaining>86400 || remaining< -1){puts("TRIP ERR");return;}
        const char *station=s+5+offset;
        if(!*station||strlen(station)>32){puts("TRIP ERR");return;}
        snprintf(trip_station,sizeof(trip_station),"%s",station);
        snprintf(trip_times,sizeof(trip_times),"%s",times);
        depart_ms=remaining<0?-1:ms()+remaining*1000LL;
        last_draw=-1;
        printf("TRIP ACK %u\n",req);
    }
    else if(!strcmp(s,"TRIP DISPLAY")){
        display_requested=eg_lcd_start()==ESP_OK;
        puts(display_requested?"TRIP DISPLAY SPI OK":"TRIP DISPLAY FAILED");
    }
    else if(!strcmp(s,"DIAG 4800") || !strcmp(s,"AUTO")) start(4800);
    else if(!strcmp(s,"DIAG 1200")) start(1200);
    else if(!strcmp(s,"STOP") || !strcmp(s,"LINK OFF")) stop("MANUAL");
    else if(!strcmp(s,"OE ON")) {
        if(active) { puts("BUSY; STOP first"); return; }
        esp_err_t e=gpio_set_level(OE,1);
        oe_hold_until=ms()+300000;
        printf("OE_GPIO=%d HOLD 300s | set_level=%s | STOP or OE OFF to release\n",gpio_get_level(OE),esp_err_to_name(e));
    }
    else if(!strcmp(s,"OE OFF")) { gpio_set_level(OE,0); oe_hold_until=0; printf("OE_GPIO=%d\n",gpio_get_level(OE)); }
    else if(!strcmp(s,"OE TEST")) { if(active){puts("BUSY; STOP first");return;} oe_test(); }
    else if(!strcmp(s,"PU39")) { if(active){puts("BUSY; STOP first");return;} pull_probe(RX,"A1_TXS_B2SIDE"); }
    else if(!strcmp(s,"PU40")) { if(active){puts("BUSY; STOP first");return;} pull_probe(TX,"A2_TXS_ESP_TXPIN"); }
    else if(!strcmp(s,"ADC9")) adc_probe(8,9);
    else if(!strcmp(s,"ADC8")) adc_probe(7,8);
    else if(!strcmp(s,"LEVEL 1")) level_set(1);
    else if(!strcmp(s,"LEVEL 0")) level_set(0);
    else if(!strcmp(s,"LEVEL OFF")) level_off();
    else if(!strcmp(s,"POLL")) poll_rx();
    else if(!strcmp(s,"LINE")) printf("OE_GPIO=%d RX_GPIO=%d baud=%d active=%d edges=%" PRIu32 "\n",gpio_get_level(OE),gpio_get_level(RX),baud,(int)active,edges);
    else puts("HELP: DIAG 4800 | DIAG 1200 | STOP | OE ON | OE OFF | OE TEST | LEVEL 1|0|OFF | POLL | LINE.");
}
void app_main(void) {
    gpio_config_t g={.pin_bit_mask=1ULL<<OE,.mode=GPIO_MODE_INPUT_OUTPUT,.pull_down_en=GPIO_PULLDOWN_ENABLE};
    ESP_ERROR_CHECK(gpio_set_level(OE,0)); ESP_ERROR_CHECK(gpio_config(&g)); ESP_ERROR_CHECK(gpio_set_level(OE,0));
    esp_err_t e=uart_driver_install(CON,4096,0,0,NULL,0);
    if(e!=ESP_OK && !uart_is_driver_installed(CON)) { printf("CONSOLE ERROR %s\n",esp_err_to_name(e)); return; }
    /* ESP-IDF default console Kconfig fixes startup at 115200.
       Set the CH343 console speed explicitly; PIC remains on UART1. */
#ifdef EDGEGUIDE_USB_BAUD
    ESP_ERROR_CHECK(uart_set_baudrate(CON,EDGEGUIDE_USB_BAUD));
#endif
    setvbuf(stdout,NULL,_IONBF,0);
    uart_config_t c={.baud_rate=4800,.data_bits=UART_DATA_8_BITS,.parity=UART_PARITY_DISABLE,
      .stop_bits=UART_STOP_BITS_1,.flow_ctrl=UART_HW_FLOWCTRL_DISABLE,.source_clk=UART_SCLK_DEFAULT};
    ESP_ERROR_CHECK(uart_param_config(U,&c));
    ESP_ERROR_CHECK(uart_set_pin(U,TX,RX,UART_PIN_NO_CHANGE,UART_PIN_NO_CHANGE));
    ESP_ERROR_CHECK(uart_driver_install(U,2048,0,64,&events,0));
    /* GPIO interrupt on the same pad; do NOT reconfigure RX GPIO mux. */
    e=gpio_install_isr_service(0);
    if(e==ESP_OK || e==ESP_ERR_INVALID_STATE) {
        if(gpio_set_intr_type(RX,GPIO_INTR_ANYEDGE)==ESP_OK && gpio_isr_handler_add(RX,edge_isr,NULL)==ESP_OK) {
            edge_ok=true; gpio_intr_disable(RX);
        }
    }
    if(!edge_ok) puts("WARN RX edge counter unavailable; raw UART remains usable");
    puts("EdgeGuide UART DIAG D1 READY | V7 | OE=0 | WiFi/peripherals OFF"); command("HELP");
    static char line[2049]; size_t len=0; bool discard=false; eg_sensor_init(); eg_gnss_init();
#ifdef EDGEGUIDE_EC11_PRESS
    ec11_init();
#endif
    for(;;) {
        uint8_t b[64]; int n=uart_read_bytes(CON,b,sizeof(b),0);
        for(int i=0;i<n;i++) {
            char ch=(char)b[i];
            if(ch=='\r'||ch=='\n') { if(!discard&&len) { line[len]=0; command(line); } len=0;discard=false; }
            else if(!discard) { if(ch && len<sizeof(line)-1) line[len++]=ch; else { discard=true;len=0; } }
        }
        if(display_requested && trip_station[0] && !active) {
            int64_t t=ms(), m=depart_ms<0?-1:depart_ms<=t?0:(depart_ms-t+59999)/60000;
            int64_t key=m+2;
            if(key!=last_draw){
                char summary[18];
                if(m<0)snprintf(summary,sizeof(summary),"NO LEAVE TIME");
                else if(m==0)snprintf(summary,sizeof(summary),"LEAVE NOW");
                else snprintf(summary,sizeof(summary),"LEAVE IN %u MIN",(unsigned)m);
                if(eg_trip_display(trip_station,trip_times,summary)!=ESP_OK){display_requested=false;puts("TRIP DISPLAY FAILED");}
                last_draw=key;
            }
        }
        eg_sensor_tick(); eg_gnss_tick();
#ifdef EDGEGUIDE_EC11_PRESS
        ec11_tick();
#endif
        if(business) pic_drain_r41();
        else if(active) { drain(); advance(); }
        else if(oe_hold_until && ms()>=oe_hold_until) { gpio_set_level(OE,0); oe_hold_until=0; printf("OE_GPIO=%d HOLD EXPIRED\n",gpio_get_level(OE)); }
        vTaskDelay(pdMS_TO_TICKS(2));
    }
}
