
#include <stdio.h>
#include <string.h>
#include <assert.h>
#include <stdarg.h>
static char emitted[4096];
static size_t emitted_len;
static int test_printf(const char *format,...) {
    va_list ap; va_start(ap,format);
    int v=vsnprintf(emitted+emitted_len,sizeof(emitted)-emitted_len,format,ap);
    va_end(ap); assert(v>=0 && (size_t)v<sizeof(emitted)-emitted_len); emitted_len+=(size_t)v;
    return v;
}
#define printf test_printf
#include "../main/main.c"
#undef printf
int64_t fake_ms;
uint8_t tx_buffer[256];
unsigned tx_len;
static void mock_frame(uint8_t type,uint8_t seq,const uint8_t *payload,uint8_t n,bool valid_crc){
    uint8_t f[EG_MAX_FRAME];
    unsigned len=eg_encode(f,type,seq,payload,n);
    if(!valid_crc)f[len-1]^=0x80;
    for(unsigned i=0;i<len;i++)if(eg_feed(&parser,f[i]))accept_pic(parser.buf);
}
static void ack(uint8_t seq,uint32_t tag,uint8_t result,uint8_t state,bool good_crc){
    uint8_t payload[EG_ACK_LEN];eg_write32(payload,tag);payload[4]=result;payload[5]=state;
    mock_frame(EG_ACK,seq,payload,sizeof(payload),good_crc);
}
static void reset(void) {
    emitted[0]=0; emitted_len=0;tx_len=0;fake_ms=0;
    memset(&sync_wait,0,sizeof(sync_wait));memset(&pic,0,sizeof(pic));memset(&parser,0,sizeof(parser));
}
int main(void){
    const char s[]="{\"v\":1,\"type\":\"sync_journey\",\"id\":\"req1\",\"journey\":{\"journey_id\":\"test\",\"projection_status\":\"READY\",\"snapshot_at\":\"2026-12-10T12:00:00Z\",\"sent_at_epoch_s\":1796904000,\"must_depart_by\":\"2026-12-10T12:01:00Z\",\"next_start_at\":\"2026-12-10T12:10:00Z\",\"next_commitment_start\":\"2026-12-10T12:10:00Z\"}}";
    reset();
    host(s,strlen(s));assert(sync_wait.active && !emitted_len && tx_len==19 && tx_buffer[3]==EG_SYNC);
    assert(eg_read32(tx_buffer+9)==60 && eg_read32(tx_buffer+13)==600 && tx_buffer[17]==EG_FLAG_IMPORTANT);
    ack(sync_wait.seq,sync_wait.tag,0,EG_STATE_TRIP,false);
    ack(sync_wait.seq+1,sync_wait.tag,0,EG_STATE_TRIP,true);
    ack(sync_wait.seq,sync_wait.tag+1,0,EG_STATE_TRIP,true);
    assert(sync_wait.active && !emitted_len);
    ack(sync_wait.seq,sync_wait.tag,0,EG_STATE_TRIP,true);
    assert(!sync_wait.active && strstr(emitted,"\"ok\":true") && strstr(emitted,"PIC_APPLIED"));
    reset();host(s,strlen(s));ack(sync_wait.seq,sync_wait.tag,0,EG_STATE_ALARM,true);
    assert(strstr(emitted,"\"ok\":false") && !strstr(emitted,"\"ok\":true"));
    reset();host(s,strlen(s));ack(sync_wait.seq,sync_wait.tag,1,0,true);
    assert(strstr(emitted,"PIC_NACK") && !strstr(emitted,"\"ok\":true"));
    reset();host(s,strlen(s));
    for(int i=0;i<3;i++){fake_ms=sync_wait.deadline;poll_pic();}
    assert(tx_len==3*19 && !memcmp(tx_buffer,tx_buffer+19,19) && !memcmp(tx_buffer,tx_buffer+38,19));
    assert(strstr(emitted,"PIC_TIMEOUT") && !strstr(emitted,"\"ok\":true"));
    reset();pic.awaiting=true;pic.deadline=100;host(s,strlen(s));
    assert(sync_wait.active && !tx_len);fake_ms=100;poll_pic();assert(tx_len==19);
    reset(); poll_pic(); assert(tx_buffer[3]==EG_GET_STATUS && !recent_pic(fake_ms));
    uint8_t st[EG_STATUS_LEN] = {0}; eg_write32(st,112);eg_write32(st+4,0);eg_write32(st+8,60);
    st[12]=EG_STATE_TRIP|EG_STATE_ALARM;
    mock_frame(EG_STATUS,pic.seq+1,st,EG_STATUS_LEN,true);assert(!recent_pic(fake_ms));
    mock_frame(EG_STATUS,pic.seq,st,EG_STATUS_LEN,true);assert(recent_pic(fake_ms) && !emitted_len);
    fake_ms=1000;poll_pic();st[12]|=EG_STATE_MUTED;st[13]=1;
    mock_frame(EG_STATUS,pic.seq,st,EG_STATUS_LEN,true);assert(strstr(emitted,"CONFIRM"));
    status();assert(strstr(emitted,"\"pic_online\":true") && strstr(emitted,"\"alarm\":0"));
    fake_ms=5000;assert(!recent_pic(fake_ms));status();assert(strstr(emitted,"\"pic_online\":false"));
    puts("ESP real main C on host stubs: no ACK on USB/CHECKSUM/old SEQ/wrong tag; applied/NACK/timeout/identical retry/poll interlock PASS");
    return 0;
}
