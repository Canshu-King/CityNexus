/*
 * EdgeGuide ESP32-S3 USB-PIC R3. USB UART0/115200 (CH343), PIC UART1/1200 8N1.
 * PIC RE1->GPIO39; GPIO40->PIC RC0 through TXS0108E; OE GPIO38.
 * PIC is authoritative: a USB sync ACK is never generated until the matching
 * PIC business ACK validates CRC, frame shape, sequence, tag and applied state.
 * This firmware does not claim GPS, Wi-Fi/BLE, TFT, or audio availability.
 */
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <inttypes.h>
#include "driver/gpio.h"
#include "driver/uart.h"
#include "esp_err.h"
#include "esp_timer.h"
#include "esp_random.h"
#include "esp_rom_sys.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "cJSON.h"
#include "trip_wire.h"
#include "pic_business.h"

#define OE GPIO_NUM_38
#define RX GPIO_NUM_39
#define TX GPIO_NUM_40
#define PIC UART_NUM_1
#define USB UART_NUM_0


#define STATUS_EXPIRES_MS 3500
#define PIC_TIMEOUT_MS 850
#define PIC_TRIES 3u
#define MAX_REL_SECONDS (604800u)
#define UNKNOWN_TIME UINT32_MAX

typedef struct {
    bool active;
    uint8_t seq;
    uint32_t tag;
    uint8_t payload[EG_SYNC_LEN];
    unsigned attempts;
    int64_t deadline;
    char id[81];
} sync_wait_t;

typedef struct {
    bool seen, awaiting;
    uint8_t seq, state, buttons;
    uint32_t tag;
    int64_t next_poll, last_seen, deadline;
    char query_id[81];
} pic_state_t;

static sync_wait_t sync_wait;
static pic_state_t pic;
static eg_parser_t parser;
static uint8_t sequence;
static uint32_t tag_nonce, event_counter, usb_seq, boot_nonce;
static int64_t next_hello, next_status, wake_seen_at;
static bool wake_known, poll_is_wake, next_is_wake;
static uint16_t wake_last;


static int64_t now_ms(void) { return esp_timer_get_time()/1000; }
static void hello(void) { puts("{\"v\":1,\"type\":\"hello\",\"firmware\":\"EdgeGuide-CityNexus-R1\"}"); }

static bool recent_pic(int64_t now) {
    return pic.seen && now-pic.last_seen <= STATUS_EXPIRES_MS;
}

static void status(void) {
    bool online=recent_pic(now_ms());
    const char *mode=!online?"PIC_WAIT":!(pic.state&EG_STATE_TRIP)?"RESYNC_REQUIRED":
        (pic.state&EG_STATE_ALARM)?"DEPART_NOW":"JOURNEY";
    unsigned alarm=online && (pic.state&EG_STATE_ALARM) && !(pic.state&EG_STATE_MUTED)?1:0;
    printf("{\"v\":1,\"type\":\"status\",\"seq\":%" PRIu32 ",\"pic_online\":%s,\"gps_fix\":false,\"mode\":\"%s\",\"alarm\":%u}\n",
           usb_seq++,online?"true":"false",mode,alarm);
}

static void reply(const char *id, bool ok, const char *code, bool pic_applied) {
    /* id is ASCII allowlisted; code values are static. */
    printf("{\"v\":1,\"type\":\"ack\",\"id\":\"%s\",\"ok\":%s,\"code\":\"%s\",\"pic_applied\":%s}\n",
           id,ok?"true":"false",code,pic_applied?"true":"false");
}

static void finish(bool applied,const char *code) {
    reply(sync_wait.id,applied,code,applied); sync_wait.active=false;
}

static bool id_valid(const char *s) {
    if(!s) return false;
    size_t n=strlen(s);
    if(n==0||n>80) return false;
    for(size_t i=0;i<n;i++){
        const unsigned char c=(unsigned char)s[i];
        if(!((c>='a'&&c<='z')||(c>='A'&&c<='Z')||(c>='0'&&c<='9')||c=='_'||c=='-')) return false;
    }
    return true;
}

static bool send_frame(uint8_t type,uint8_t seq,const uint8_t *p,uint8_t n) {
    uint8_t bytes[EG_MAX_FRAME];
    unsigned count=eg_encode(bytes,type,seq,p,n);
    if(!count) return false;
    for(unsigned i=0;i<count;i++) {
        if(uart_write_bytes(PIC,bytes+i,1)!=1 || uart_wait_tx_done(PIC,pdMS_TO_TICKS(80))!=ESP_OK) return false;
        /* Verified D1 receiver requires a software UART margin after each byte. */
        if(i+1<count) esp_rom_delay_us(2000);
    }
    return true;
}

static void tx_sync(void) {
    ++sync_wait.attempts;
    if(!send_frame(EG_SYNC,sync_wait.seq,sync_wait.payload,EG_SYNC_LEN)) { finish(false,"PIC_UART_TX"); return; }
    sync_wait.deadline=now_ms()+PIC_TIMEOUT_MS;
}

static void event_confirm(void) {
    printf("{\"v\":1,\"type\":\"event\",\"id\":\"pic-%08" PRIx32 "-%" PRIu32 "\",\"action\":\"CONFIRM\"}\n",
           boot_nonce,++event_counter);
}

static void accept_pic(const uint8_t *f) {
    uint8_t n=f[2],type=f[3],seq=f[4];
    const uint8_t *p=f+5;
    if(pic.awaiting && now_ms()>pic.deadline) return;
    if(type==EG_ACK && n==EG_ACK_LEN && sync_wait.active &&
       sync_wait.attempts && seq==sync_wait.seq && eg_read32(p)==sync_wait.tag) {
        if(p[4]!=0) finish(false,p[4]==2?"PIC_DUPLICATE_TAG":"PIC_NACK");
        else if(!(p[5]&EG_STATE_TRIP)||(p[5]&~EG_STATE_MASK)) finish(false,"PIC_INVALID_STATE");
        else {
            pic.tag=sync_wait.tag; pic.state=p[5];
            /* Only STATUS establishes freshness for K1 counter and PIC status. */
            pic.next_poll=0;
            finish(true,"PIC_APPLIED");
        }
        return;
    }
    if(type==0x36 && n==2 && pic.awaiting && poll_is_wake && seq==pic.seq) {
        int64_t now=now_ms();
        uint16_t count=(uint16_t)p[0]|(uint16_t)p[1]<<8;
        bool fresh=wake_known&&now-wake_seen_at<3500;
        if(!fresh) puts("{\"v\":1,\"type\":\"wake_state\",\"ready\":true}");
        else if(count>wake_last || (wake_last==UINT16_MAX && !count)){
            printf("{\"v\":1,\"type\":\"event\",\"id\":\"picwake-%08" PRIx32 "-%" PRIu32 "\",\"action\":\"WAKE\",\"source\":\"pic\"}\n",
                   boot_nonce,++event_counter);
        }
        wake_last=count;wake_known=true;wake_seen_at=now;pic.awaiting=false;
        return;
    }
    if(type!=EG_STATUS || n!=EG_STATUS_LEN || !pic.awaiting || poll_is_wake || seq!=pic.seq) return;
    uint32_t tag=eg_read32(p), depart=eg_read32(p+4), next=eg_read32(p+8);
    uint8_t state=p[12],button=p[13];
    if((state&~EG_STATE_MASK) || !!tag != !!(state&EG_STATE_TRIP) ||
       (depart!=UNKNOWN_TIME && depart>MAX_REL_SECONDS) ||
       (next!=UNKNOWN_TIME && next>MAX_REL_SECONDS)) return;
    bool was_online=recent_pic(now_ms());
    if(was_online && tag && tag==pic.tag && button!=pic.buttons) event_confirm();
    pic.buttons=button; pic.tag=tag; pic.state=state;
    pic.last_seen=now_ms(); pic.seen=true; pic.awaiting=false;
    if(pic.query_id[0]) { status(); reply(pic.query_id,true,"PIC_STATUS",false); pic.query_id[0]=0; }
}

static void poll_pic(void) {
    int64_t now=now_ms();
    if(pic.awaiting && now>=pic.deadline) {
        pic.awaiting=false;
        if(pic.query_id[0]) { status();reply(pic.query_id,false,"PIC_TIMEOUT",false);pic.query_id[0]=0; }
    }
    if(sync_wait.active) {
        if(!sync_wait.attempts&&!pic.awaiting) tx_sync();
        else if(sync_wait.attempts&&now>=sync_wait.deadline) {
            if(sync_wait.attempts<PIC_TRIES) tx_sync(); else finish(false,"PIC_TIMEOUT");
        }
        return;
    }
    if(!pic.awaiting && now>=pic.next_poll) {
        pic.seq=++sequence;
        poll_is_wake=next_is_wake && !pic.query_id[0];
        next_is_wake=!poll_is_wake;
        pic.awaiting=send_frame(poll_is_wake?0x35:EG_GET_STATUS,pic.seq,NULL,0);
        pic.deadline=now_ms()+PIC_TIMEOUT_MS;
        pic.next_poll=now+350;
        if(!pic.awaiting && pic.query_id[0]) {
            reply(pic.query_id,false,"PIC_UART_TX",false);pic.query_id[0]=0;
        }
    }
}

static const char *string_value(const cJSON *o,const char *name) {
    const cJSON *v=cJSON_GetObjectItemCaseSensitive(o,name);
    return cJSON_IsString(v)?v->valuestring:NULL;
}

static bool optional_time(const cJSON *j,const char *name,int64_t sent_at,uint32_t *out) {
    const cJSON *node=cJSON_GetObjectItemCaseSensitive(j,name);
    if(!node || cJSON_IsNull(node)){*out=UNKNOWN_TIME;return true;}
    int64_t target;
    if(!cJSON_IsString(node)||!eg_iso_epoch(node->valuestring,&target)) return false;
    int64_t delta=target-sent_at;
    if(delta>(int64_t)MAX_REL_SECONDS) return false;
    /* The device monotonic clock is authoritative after accepting this relative baseline. */
    *out=(uint32_t)(delta<0?0:delta);
    return true;
}

static bool snapshot_payload(const cJSON *j,uint8_t *p) {
    const char *state=string_value(j,"projection_status");
    int64_t snapshot, sent;
    const cJSON *clock=cJSON_GetObjectItemCaseSensitive(j,"sent_at_epoch_s");
    if(!state||strcmp(state,"READY")||!id_valid(string_value(j,"journey_id"))||
       !eg_iso_epoch(string_value(j,"snapshot_at"),&snapshot)||
       !cJSON_IsNumber(clock)|| !(clock->valuedouble>=1700000000.0&&clock->valuedouble<=4102444800.0)) return false;
    sent=(int64_t)clock->valuedouble;
    if((double)sent!=clock->valuedouble||snapshot>sent+5) return false;
    uint32_t depart,next,commit;
    if(!optional_time(j,"must_depart_by",sent,&depart)||
       !optional_time(j,"next_start_at",sent,&next)||
       !optional_time(j,"next_commitment_start",sent,&commit)) return false;
    if(next==UNKNOWN_TIME) next=commit;
    if(depart!=UNKNOWN_TIME && (next!=UNKNOWN_TIME&&next<depart)) return false;
    /* No schedule must not leave an old live reminder on the terminal. */
    eg_write32(p+4,depart); eg_write32(p+8,next);
    p[12]=commit!=UNKNOWN_TIME && commit>0 ? EG_FLAG_IMPORTANT : 0;
    return true;
}

void eg_pic_host(const cJSON *msg, const char *kind, const char *id) {
    if(!strcmp(kind,"get_status")){
        if(pic.query_id[0]||sync_wait.active) { reply(id,false,"PIC_BUSY",false);return; }
        strcpy(pic.query_id,id);
        if(!pic.awaiting) pic.next_poll=0;
    } else if(!strcmp(kind,"sync_journey")){
        if(sync_wait.active||pic.query_id[0]) { reply(id,false,"PIC_BUSY",false);return; }
        const cJSON *j=cJSON_GetObjectItemCaseSensitive(msg,"journey");
        if(!cJSON_IsObject(j)||!snapshot_payload(j,sync_wait.payload)) { reply(id,false,"TIMEBASE_OR_PLAN_INVALID",false);return; }
        sync_wait.tag=++tag_nonce; if(!sync_wait.tag) sync_wait.tag=++tag_nonce;
        eg_write32(sync_wait.payload,sync_wait.tag);
        sync_wait.seq=++sequence; sync_wait.attempts=0;
        strcpy(sync_wait.id,id); sync_wait.active=true;
        if(!pic.awaiting) tx_sync();
    }
}
bool eg_pic_busy(void){return sync_wait.active || pic.query_id[0];}
void eg_pic_reset(void){
    memset(&pic,0,sizeof(pic));memset(&sync_wait,0,sizeof(sync_wait));memset(&parser,0,sizeof(parser));
    boot_nonce=esp_random();tag_nonce=esp_random();sequence=(uint8_t)esp_random();
    next_hello=0;next_status=0;wake_seen_at=0;wake_known=false;wake_last=0;poll_is_wake=false;next_is_wake=true;
}
void eg_pic_feed(uint8_t c){if(eg_feed(&parser,c))accept_pic(parser.buf);}
void eg_pic_tick(void){
    int64_t time=now_ms();
    if(time>=next_hello){hello();status();next_hello=time+5000;next_status=time+1000;}
    else if(time>=next_status){status();next_status=time+1000;}
    if(wake_known&&time-wake_seen_at>=3500){wake_known=false;puts("{\"v\":1,\"type\":\"wake_state\",\"ready\":false}");}
    poll_pic();
}
