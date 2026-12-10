#include <stdio.h>
#include <string.h>
#include <assert.h>
#include <stdarg.h>
static char out[4096];
static size_t used;
static int capture_printf(const char *fmt,...){
 va_list ap;va_start(ap,fmt);int n=vsnprintf(out+used,sizeof(out)-used,fmt,ap);
 va_end(ap);assert(n>=0&&(size_t)n<sizeof(out)-used);used+=(size_t)n;return n;
}
static int capture_puts(const char *s){return capture_printf("%s\n",s);}
#define printf capture_printf
#define puts capture_puts
#include "../main/pic_business.c"
#undef printf
#undef puts
int64_t fake_ms;
uint8_t tx_buffer[256];
unsigned tx_len;

static void mock(uint8_t seq,uint16_t count,bool valid) {
    uint8_t p[2]={(uint8_t)count,(uint8_t)(count>>8)}, bytes[20];
    const uint8_t n=eg_encode(bytes,0x36,seq,p,sizeof(p));
    if(!valid)bytes[n-1]^=1;
    for(unsigned i=0;i<n;i++)eg_pic_feed(bytes[i]);
}
static void clear_output(void){used=0;out[0]='\0';}
static void arm_poll(void){pic.awaiting=true;pic.seq++;pic.deadline=fake_ms+850;poll_is_wake=true;}
static void mock_keys(uint8_t seq,uint8_t caps,uint16_t id,uint8_t code) {
    uint8_t p[5]={caps,0,(uint8_t)id,(uint8_t)(id>>8),code},bytes[20];
    const uint8_t n=eg_encode(bytes,0x38,seq,p,sizeof(p));
    for(unsigned i=0;i<n;i++)eg_pic_feed(bytes[i]);
}
static void next_key_poll(void) {
    fake_ms+=350;pic.next_poll=fake_ms;next_is_wake=true;tx_len=0;
    poll_pic();assert(pic.awaiting&&poll_is_keys&&tx_len==9&&tx_buffer[3]==0x37);
}
static void test_keys(void){
    fake_ms=0;tx_len=0;clear_output();eg_pic_reset();
    next_key_poll();assert(keys_baseline&&tx_buffer[5]==0);
    mock_keys(pic.seq,1,0,3);assert(pic.awaiting&&!used);
    mock_keys(pic.seq,1,0,0);assert(keys_known&&!pic.awaiting&&strstr(out,"key_state"));
    clear_output();next_key_poll();assert(tx_buffer[5]==2);
    mock_keys(pic.seq+1,1,23,3);assert(pic.awaiting&&!used);
    mock_keys(pic.seq,1,23,17);assert(pic.awaiting&&!used);
    mock_keys(pic.seq,1,23,3);assert(!pic.awaiting&&strstr(out,"K2_SHORT"));
    clear_output();next_key_poll();assert(tx_buffer[5]==1&&tx_buffer[6]==23);
    mock_keys(pic.seq,1,23,3);assert(!strstr(out,"K2_SHORT"));
    clear_output();next_key_poll();
    mock_keys(pic.seq,3,24,17);assert(strstr(out,"M01")&&strstr(out,"\"matrix\":true"));
    fake_ms=0;tx_len=0;clear_output();eg_pic_reset();
    next_key_poll();fake_ms=pic.deadline;tx_len=0;poll_pic();
    assert(keys_legacy&&strstr(out,"\"ready\":false"));
    pic.awaiting=false;pic.next_poll=fake_ms;next_is_wake=true;tx_len=0;poll_pic();
    assert(pic.awaiting&&!poll_is_keys&&tx_len==6&&tx_buffer[3]==0x35);
}

int main(void){
    eg_pic_reset();
    keys_legacy=true;keys_probe_after=INT64_MAX; /* exercise the legacy peer */
    poll_pic();assert(tx_len==6&&tx_buffer[3]==0x35&&pic.awaiting&&poll_is_wake);
    mock(pic.seq+1,110,true);assert(pic.awaiting&&!used);
    mock(pic.seq,110,false);assert(pic.awaiting&&!used);
    mock(pic.seq,110,true);assert(!pic.awaiting&&strstr(out,"wake_state")&&!strstr(out,"\"action\":\"WAKE\""));
    clear_output();arm_poll();mock(pic.seq,110,true);assert(!used);
    arm_poll();mock(pic.seq,111,true);assert(strstr(out,"\"action\":\"WAKE\"")&&strstr(out,"\"source\":\"pic\""));
    clear_output();mock(pic.seq,111,true);assert(!used);
    fake_ms=4500;eg_pic_tick();assert(strstr(out,"\"ready\":false"));clear_output();
    arm_poll();mock(pic.seq,0,true);assert(strstr(out,"\"ready\":true")&&!strstr(out,"\"action\":\"WAKE\""));
    clear_output();arm_poll();mock(pic.seq,1,true);assert(strstr(out,"\"action\":\"WAKE\""));
    clear_output();arm_poll();mock(pic.seq,0,true);assert(!used); /* PIC reset */
    arm_poll();fake_ms=6000;mock(pic.seq,1,true);assert(!used); /* late frame */
    puts("PASS: WAKE exact CRC+SEQ, first baseline, no duplicate, reset, disconnection and late frame");
    test_keys();
    puts("PASS: physical key capability, ACK/dedup, matrix guard and legacy fallback");
    return 0;
}
